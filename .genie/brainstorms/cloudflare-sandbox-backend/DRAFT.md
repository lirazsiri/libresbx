# Brainstorm: Cloudflare remote sandbox provider

## Wish Readiness

**WRS: 100/100**

- Problem: filled
- Scope: filled
- Decisions: filled
- Risks: filled
- Criteria: filled

## Problem

LibreSBX requires local KVM and Microsandbox. Users need an explicit
Cloudflare-hosted option that keeps the ordinary CLI and lifecycle experience
where Cloudflare provides equivalent primitives, without any silent fallback
to local execution.

## Current Direction

Add `local` and `cloudflare` providers behind one provider-neutral application
lifecycle. Local remains the default. Cloudflare is selected explicitly with
`--provider cloudflare` or saved host configuration, after which ordinary
`run`, `ls`, `exec`, `sync`, `stop`, `rm`, `cp`, dry-run, selection, and
terminal concepts remain the interface.

The remote adapter talks over authenticated HTTPS/WSS to a user-deployed,
version-pinned Worker gateway built on Cloudflare's official Sandbox SDK and
base image. The gateway adds only the pieces the stock bridge does not provide:
provider-authoritative LibreSBX inventory, one current R2 backup pointer, and
an active-workload lease. It does not build a scheduler, general recovery
engine, credential database, or custom runtime.

R2 is required because a Cloudflare sandbox filesystem is ephemeral after the
container sleeps. The gateway creates one current SDK backup after durable
workspace mutations and restores it before later use. Backup TTL is a required
deployment setting, and a dedicated bucket lifecycle longer than that TTL
bounds abandoned objects.

## Repository and Platform Fit

The current code centralizes Microsandbox launch and management in
`microsandbox_backend.py`, compatibility parsing in `sbx_compat`, and Git return
in `git_return.py`. Implementation must extract application-owned lifecycle
policy and normalized provider requests rather than make Cloudflare emulate
`msb` arguments.

Cloudflare's official Sandbox SDK provides Containers/VMs, streamed command and
file operations, sessions, PTY WebSockets, outbound policy/interception, and R2
backup/restore. RPC transport supports streaming beyond the earlier bridge
file limit. A thin gateway is therefore sufficient; raw Containers
orchestration would duplicate the SDK.

## Scope

### In

- Explicit `local|cloudflare` provider selection using CLI and existing
  project/global config precedence.
- A provider-neutral boundary for managed launch, inventory, execution,
  synchronization, copy, stop, and remove.
- A pinned, user-deployed Cloudflare gateway with HTTPS Bearer authentication,
  exact capability preflight, bounded transport, and secret redaction.
- Isolated Git workspace import and committed-Git return without a public
  remote, using one bounded RPC stream.
- A single-tenant authoritative catalog, one current R2 backup, revision
  preconditions, and one active-workload lease.
- Provider-native `--no-net`.
- OpenAI/Anthropic API-key interception from deployment-owned Worker secrets
  for matching built-in agent workloads; configuring either secret is optional.
- Fake-gateway tests, credential-free Node CI, required secret-gated real
  lifecycle proof, exact-source-commit setup/upgrade/decommission documentation, a
  support reference, and trust/retention/cost explanation.

### Out

- Local-to-remote migration, local fallback, and cross-provider inventory.
- Live writable binds, disabled Git isolation, and non-Git live directories.
- Host OAuth projection/refresh, dynamic host credential storage, the enhanced
  host image/file paste helper, advanced network rules, and public tunnels.
- Per-sandbox resource sizing, multi-class routing, dynamic images, or guest
  image builds.
- Raw Containers control, a custom VMM, Kubernetes, a generic remote execution
  protocol, multi-tenancy, warm pools, snapshot history, background
  reconciliation, cleanup queues, or automatic workload replay.
- A package version bump outside release work.

## Settled Decisions

1. Local remains default and Cloudflare selection is explicit.
2. Management targets exactly one selected provider and never probes another.
3. The application owns lifecycle policy; provider adapters own runtime
   mechanics; only the local adapter understands Microsandbox.
4. One user-deployed gateway and Bearer key is one v1 tenant.
5. The gateway is authoritative for remote inventory, fixed deployment class,
   current backup, and active workload.
6. One bounded tar/Git artifact streams over SDK RPC; no chunk protocol.
7. One current R2 backup uses operator-configured TTL. A longer bucket lifecycle
   bounds orphans; superseded cleanup deletes the SDK's documented two keys.
8. Mutations require the inspected catalog revision. Stale or concurrent work
   fails, and an uncertain workload response is never replayed automatically.
9. The sole lease models a process or PTY that can outlive its client
   connection. Stop/remove refuse it unless explicitly forced.
10. Later operations reconcile that lease by querying the recorded provider
    process: live stays busy, terminal completes the backup boundary, unknown
    is force-only, and deadline alone never clears it.
11. Backup starts only after the tracked foreground process group is terminal.
    Detached/unmanaged writers are unsupported; only completed writes receive
    the SDK's consistency guarantee.
12. Stop snapshots and destroys. Remove deletes container plus current backup
    before the record disappears; partial deletion stays visibly `deleting`
    and repeated `rm` retries it.
13. Wrangler `containers[].instance_type` fixes the sole instance class;
    Cloudflare rejects
    per-sandbox CPU/memory inputs before network activity.
14. `--no-net` uses provider-native outbound policy. Advanced rules are later.
15. Built-in-agent API-key interception is implemented with Worker secrets
    injected only at exact approved HTTPS destinations/headers during a
    matching active workload; configuring either secret is optional. Host
    OAuth is later.
16. HTTPS/WSS, same-origin authorization, exact pinned capability preflight,
    and no local fallback are mandatory.
17. Deploy the gateway from `cloudflare-gateway/` at an exact recorded commit with
    stable `SANDBOX`, `COORDINATOR`/`Coordinator`, and `BACKUP_BUCKET` bindings;
    production backup configuration includes account ID, bucket name, scoped
    R2 keys, and TTL; the Python wheel does not bundle it and release work later
    maps the commit to a tag.
18. Cloudflare, the gateway, R2, and the network path become trusted with host
    source and optional API keys; guest data remains untrusted.

## Alternatives

### Stock bridge plus host registry

Smaller deployed code, but remote inventory and persistence ownership would
depend on the originating host and drift from provider state.

### Thin SDK gateway (chosen)

Adds only authoritative metadata, one backup pointer, and active-workload
admission around the official SDK primitives.

### Raw Containers controller

Would recreate process, file, PTY, network, and persistence machinery already
provided by the Sandbox SDK.

## Risks

- Cloudflare and the user deployment become trusted with source and optional
  API keys; setup and docs must state this changed boundary.
- SDK/toolchain/image contracts may change; pin them and fail exact preflight
  before upload or acquisition.
- A response can be lost after a command or backup publication; expose
  revisions and inventory, retain the prior backup before publication, and
  never replay uncertain workloads.
- SDK restore TTL does not delete R2 data; use scoped credentials, delete exact
  documented keys, and require a longer bucket lifecycle.
- Allowed upstreams can reflect an injected API key; pin destination/header
  placement and document the limitation rather than scanning output.
- Remote transfer, fixed compute, keepalive, R2, Workers, and egress cost more
  than local use; keep remote selection explicit and make deployed settings
  inspectable.

## Acceptance Criteria Summary

- Default local behavior and Microsandbox discovery remain unchanged.
- Cloudflare uses ordinary CLI concepts without probing or falling back to
  local.
- Isolated Git workspaces, streamed commands, raw PTY, sync, stop/restore,
  repeatable remove, and inventory work through the remote catalog.
- More than 32 MiB streams without a public remote or custom chunk protocol.
- Mutation success is durable only after publishing the new R2 backup;
  revision conflicts and response loss never replay a workload.
- TTL/expiry, fixed class, active state, and partial deletion are inspectable.
- Offline mode applies before execution; optional Worker-secret interception
  keeps API keys out of guest and durable state.
- Unsupported local-only capabilities fail before network activity with an
  exact alternative.
- Fake tests and a recorded secret-gated real run prove lifecycle, transfer,
  Git return, PTY, persistence, credential isolation, cleanup, and no fallback.
- Documentation covers deployment, upgrade, key rotation, decommission,
  support boundaries, uncertainty, trust, retention, and cost without a
  version bump.
