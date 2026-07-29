# Design: Cloudflare remote sandbox provider

| Field | Value |
|-------|-------|
| **Slug** | `cloudflare-sandbox-backend` |
| **Date** | 2026-07-29 |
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
- Preserve one current workspace across Cloudflare sleep/recreation with a
  pinned Restic client and one repository per sandbox in R2.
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
- User-visible snapshot history, background reconciliation, a general cleanup
  daemon/queue beyond the one bounded deletion tombstone alarm, a general
  operation journal, or automatic workload replay.
- A protected or append-only recovery vault. Restic persistence is guest-owned:
  a sandbox may inspect, corrupt, or delete its own repository, but must not
  reach gateway secrets or another sandbox's prefix.
- A package version bump outside explicit release work.

## Approach

Introduce a deep provider-neutral application boundary rather than emulating
`msb`. `sbx_compat` classifies public syntax into the minimum normalized
requests needed by the current local provider and the new Cloudflare provider.
A `SandboxApplication` owns workspace planning, provider selection,
selector/reuse rules, concurrent-session admission, template policy,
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
and outbound policy to Cloudflare's official Sandbox SDK. A pinned Restic
binary in the container reads and writes the sandbox's dedicated R2 prefix
through R2's S3-compatible API. The gateway adds only authenticated capability
reporting, a single-tenant sandbox catalog, one current Restic snapshot
pointer, an active-session registry, and a short exclusive checkpoint gate.
One gateway deployment and Bearer key is one v1 tenant.

### Minimal gateway state and lifecycle

One Coordinator Durable Object is the authoritative catalog and serializer at
the expected single-user scale. A sandbox record contains:

- LibreSBX name and workspace identity;
- Cloudflare sandbox ID and creation time;
- the deployment-fixed instance class and lifecycle state;
- current Restic snapshot ID, workspace/durable revision, KDF contract version
  `1`, and optional exclusive lifecycle gate for checkpoint, restore, stop, or
  remove, or a deletion tombstone with final-sweep time; and
- a bounded session map containing each provider session ID, nullable process
  ID, stable admission ID, bounded command display, kind, start time,
  exit/sync result when terminal, observed state (`starting`, `preparing`,
  `launching`, `active`, `unknown`, or `ended-pending-sync`), and nullable
  attachment claim (`generation`, state, heartbeat deadline). Live, uncertain,
  and pending-sync records together are capped by the provider-neutral
  contract at 256 per sandbox.

For the Cloudflare provider, this gateway-side record and Cloudflare's
provider-observable session/process state are canonical. The host keeps no
authoritative active-session shadow and cannot clear, manufacture, or override
remote liveness. A fresh CLI process or another host configured for the same
single-tenant deployment obtains the same inventory, session IDs, attach
targets, and reconciled state from the gateway. The local provider retains its
existing local Microsandbox authority.

Lifecycle/catalog operations such as restore, stop, and remove supply the
revision returned by their preceding inspect; a stale revision is rejected
before mutation. Ordinary exec and PTY admission does not use that stale-read
rule to serialize workloads. Instead, the Coordinator transaction atomically
admits each idempotently identified request against the latest record,
allocates its `starting` session entry, and returns stable provider IDs. The
later keepalive-confirmed `launching` transaction advances the workspace
revision before any workload provider call. Each call
creates or attaches to an explicit Sandbox SDK session, separate sessions
retain independent shell state, and all sessions intentionally share the
sandbox filesystem and process space. A dropped PTY connection is not process
exit. The session map contains only live, uncertain, or narrowly pending-sync
work, not general request history, and the client never automatically retries
a workload after an uncertain response.

This follows Cloudflare's documented model rather than emulating it:
[Sessions](https://developers.cloudflare.com/sandbox/api/sessions/) explicitly
support parallel execution and
[Session management](https://developers.cloudflare.com/sandbox/concepts/sessions/)
describes sessions as terminal tabs sharing one computer, filesystem, and
process space.

Before each of `sessions`, `attach`, `sync`, `exec`, managed `run`, `stop`, and
`rm` makes its own selection, admission, synchronization, or lifecycle
decision, the gateway performs the provider-neutral bounded reconciliation
pass against at most 256 records. Reconciliation updates liveness, attachment,
and pending-sync state first; no entry point reasons from a stale host cache.

Session start and terminal-state reconciliation update the map
transactionally. A live process remains writer-active; unknown provider status
remains active/uncertain and force-only. A terminal detachable process becomes
`ended-pending-sync` with its bounded exit status, workspace revision, and
trusted workspace identity—not a host path—until an eligible host completes
the provider-neutral Git sync or explicit force/discard resolves it. This is
the narrow session result required by the shared contract, not general command
history. Writer-active and pending-sync are separate: pending sync does not
block a quiescent Restic checkpoint, but it blocks autostop, keepalive release,
and ordinary destructive lifecycle completion. A deadline is diagnostic and
never clears live, uncertain, or pending state by itself.

Detachable terminals use a gateway-serialized attachment claim because the
Cloudflare SDK itself permits multiple clients. Attach compare-and-swaps one
live unattached entry to an `attaching` claim with a unique connection
generation/token before proxying. Provider ready moves the matching claim to
`attached`. The client heartbeats every 30 seconds; after 90 seconds without a
heartbeat the gateway may atomically move the old generation to `revoked`,
generation-gate both client-to-provider and provider-to-client frames, and
close the old proxy/WebSocket before activating the new claim. If close
acknowledgement is unavailable, both-direction generation checks still drop
all old input and output. Every input, resize, and output frame is forwarded
only while its generation remains current. Close clears only the matching
generation; an old close cannot clear a newer attachment. This enforces the
shared one-client contract without treating attachment as process liveness or
workspace mutation.

Admission is crash-safe without replaying commands. The client supplies a
stable idempotency token. The Coordinator transaction either returns its
existing entry or allocates one gateway admission ID plus deterministic,
provider-valid session and process IDs in `starting` without dirtying the
workspace. A one-winner transition moves it to `preparing`; that caller must
successfully apply provider keepalive before a second compare-and-swap moves
the same generation to `launching`, advances the workspace revision, and
returns launch authority before the gateway calls
`createSession({id})` and, for noninteractive/background work,
`startProcess(..., {processId})`. That compare-and-swap returns a one-use
launch grant only to the caller that wins the `preparing` to `launching`
transition. Concurrent calls with the same idempotency token receive the
existing entry and may only attach or reconcile; they never call
`createSession()`, `startProcess()`, or `terminal()`.

`starting` and `preparing` are launch-capable reservations: both block the
zero-writer checkpoint transition even though they have not dirtied the
workspace. Creating either state requires no lifecycle gate, and the
`preparing` to `launching` compare-and-swap rechecks that the same reservation
still owns admission and no lifecycle gate exists before it advances the
revision or grants any provider call. Conversely, checkpoint acquisition
requires zero writer-active entries and zero launch-capable reservations, then
closes admission atomically. Thus a final writer cannot start Restic while an
older admission later launches.

The SDK's custom IDs and `listProcesses()` let later reconciliation adopt the
one matching process after a crash between provider launch and catalog update.
A crash in `starting` proves no provider
call was authorized and clears the entry. A `preparing` crash proves no
workload launch was authorized; reconciliation idempotently confirms
keepalive, then clears the unlaunched entry. Policy restoration first acquires
a short lifecycle-gate transition that closes `starting` to `preparing` and
`preparing` to `launching`, then performs a serialized second bounded
reconciliation. Only if that pass confirms no `preparing`, `launching`,
`active`, `unknown`, or `ended-pending-sync` record and no uncleared attachment
claim may the gateway restore the deployment's user keepalive/autostop policy
while still holding the gate. It releases admission only after the provider
restore call completes. An already-created `starting` entry waits at
`preparing`; after release its winner must enable keepalive again before any
launch grant. `starting` alone does not retain keepalive because it has no
provider authority. Once
`launching` was recorded, absence of the exact provider
process is uncertain,
not proof that the command never ran: it remains visible and force-only, and
the gateway never launches it again. A PTY in `launching` likewise remains
uncertain unless the gateway recorded the provider terminal's ready event as
`active`; mere existence of its pre-created SDK session does not authorize a
new `terminal()` call. Force deletes any matching provider session/process
before clearing the entry. Thus both launch crash windows yield at most one
canonical session and never an untracked duplicate. Reattaching to an existing
live detached/unattached `active` terminal claims a new attachment generation
without advancing the workspace revision; an already attached/current claim
follows the provider-neutral refusal.

Any admitted mutating session advances the workspace revision and marks it
dirty. A session that exits while another tracked writer remains returns its
process result without claiming a new durable snapshot. When the writer-active
set reaches zero, the completing/reconciling request atomically closes new
workload admission with the checkpoint gate, confirms every recorded
foreground process and SDK-tracked process group is terminal, then launches
the image-owned Restic
binary with an exact repository URL, temporary R2 credentials limited to
`restic/v1/<sandbox-id>/`, and the derived repository password. New exec and
PTY admission waits or reports checkpoint-busy only for this exclusive
lifecycle interval. A still-running descendant leaves its session active until
it exits or force terminates its process group. This prevents a known writer
from racing the filesystem scan; untracked OS-detached writers outside
LibreSBX's first-class session registry are unsupported.

Restic publishes a snapshot only after its backup completes. The gateway
verifies the returned snapshot ID and compare-and-swaps the catalog pointer
from the checkpoint gate's captured current workspace revision—not from any
session's admission or earlier inspected revision. Publication succeeds only
while that exact revision remains current and owned by the same closed gate;
new workload admission cannot advance it until gate release. The last
completing mutating request reports the new durable revision only after this
CAS; earlier overlapping requests report their process result and the
still-dirty workspace revision. Failure before publication retains the prior
snapshot; packs uploaded by an
interrupted backup remain unreferenced until later maintenance. If the CAS
publishes but the response is lost, inventory reveals the new durable revision
and the client never replays the workload. After publication, the gateway
forgets every snapshot except the exact catalog-selected ID, then runs
`restic prune --max-unused unlimited` to delete wholly unused packs while
avoiding remote data-pack repacking. Cleanup failure is a visible warning and
is retried at the next durability boundary; it does not invalidate the
published snapshot. The benchmark measures the consequences of this fixed v1
policy but is informational and does not defer the Restic architecture
decision.

Provider keepalive is an ordered lifecycle invariant, not a client hint. The
first admission enables it successfully before any workload launch grant.
`preparing`, `launching`, `active`, `unknown`, and `ended-pending-sync` records
all keep it enabled. After the last writer checkpoint publishes, deferred host
sync completes or is explicitly discarded, and attachment claims clear, the
gateway acquires the short policy-restoration lifecycle gate. That gate blocks
new preparation and launch grants while a second bounded reconciliation checks
the complete retaining-state set and the provider restore call applies the
deployment's explicit user keepalive/autostop policy. Admission resumes only
after that call completes; any waiting `starting` admission must subsequently
enable keepalive before launch.
Failure to enable keepalive prevents launch; failure to restore the user policy
leaves the sandbox visibly running with retry guidance rather than claiming
autostop. Stop/remove lifecycle gates override this transition only after their
normal or forced sync/discard decision is complete.

Ordinary stop/remove first reconcile, refuse live or uncertain writers, and
complete eligible pending host sync; unavailable host context remains visibly
`ended-pending-sync` and prevents completion. Stop creates a Restic snapshot
only when the workspace revision is not already durable, then destroys the
active container while keeping the catalog record. `stop --force` first closes
admission, terminates all tracked sessions and process groups, waits for their
observed terminal state, and still attempts this Restic checkpoint before
applying the provider-neutral explicit sync/discard decision.
The attempt is worthwhile even though the provider cannot prove that no
untracked OS-detached writer remains. A failed checkpoint preserves the prior
durable snapshot, reports that the latest state was not saved, and does not
claim durable success. The container remains available for an explicit retry
rather than destroying the only copy of the dirty workspace.
Restore uses the catalog's exact snapshot ID into a fresh workspace before any
untrusted workload starts. Before a serialized repository operation, the
gateway asks Restic to remove stale locks; it never clears a lock while a
catalog writer is active. Forced remove uses the same terminate-then-explicit
discard ordering before it
destroys the container, records a `deleting` tombstone with the maximum
credential expiry and a one-hour post-expiry confirmation time, and immediately
lists/deletes only the sandbox's R2 prefix. Destroying the container closes its
in-flight connections. This first sweep releases ordinary storage promptly but
does not claim irrevocable deletion while an exfiltrated temporary credential
may still recreate objects.

The single Coordinator Durable Object has one alarm slot, so tombstone creation
preserves or schedules the earliest deadline rather than overwriting it with a
later one. Each alarm invocation serially processes at most 16 due tombstones
and one R2 page of at most 1,000 objects per tombstone. At credential expiry it
uses the Worker-held parent R2 credentials through the pinned S3 client/signing
library to list at most one page of 1,000 incomplete multipart uploads under
the exact prefix, abort those uploads, and sweep at most one 1,000-object page.
It retains the tombstone through the one-hour guard. At or after the guard, a
later confirmation must observe both zero objects and zero incomplete
multipart uploads before deleting the record. Remaining multipart/object pages
or due tombstones schedule the next alarm immediately; otherwise the handler
schedules the earliest future deadline. Each per-tombstone failure is recorded
and explicitly rescheduled, without relying only on Cloudflare's finite
automatic alarm retries. Repeated `rm` may advance bounded cleanup but cannot
remove the tombstone early.

The gateway deployment pins `limits.subrequests` to `50000` in
`wrangler.jsonc`. The worst bounded alarm pass performs no more than 16,000
individual multipart aborts plus 48 list/batch-delete requests, leaving
explicit headroom below that configured limit. Capability preflight reports
and validates the exact limit, and static/fake tests fail if the batch bounds
can exceed it.

Alarm execution is also bounded below Cloudflare's 15-minute Durable Object
alarm wall time. Before any network I/O, the handler schedules a crash-safe
continuation heartbeat for nine minutes later. Every R2 request has a
15-second abort timeout, and the handler starts no new tombstone or R2 request
after eight minutes elapsed. Object/upload cursors advance only after the
corresponding idempotent delete/abort succeeds. Normal completion overwrites
the heartbeat with an immediate continuation for due work or the earliest
future deadline. A hard termination therefore leaves the tombstone, its last
confirmed cursor, and a future alarm intact instead of depending on finite
automatic retries.

This finalizer covers normal and interrupted Restic activity. Because the
repository is guest-owned and temporary credentials may be exfiltrated, it
does not promise cryptographic erasure against a guest deliberately starting
an external write at the expiry boundary; that accepted limitation and
deployment-level bucket deletion are documented. There is no general recovery
command, operation history, phased mutation journal, cleanup daemon, or
separate cleanup queue.

R2 lifecycle rules must not age-delete objects inside a live Restic repository
because old packs may still contain data referenced by the current snapshot.
The repository persists until `rm` or deployment decommission. Restic
retention keeps one current snapshot; best-effort forget/prune reclaims
unreferenced packs. The setup and decommission guides make continuing storage
cost and master-key backup explicit.

### Restic credential boundary

The gateway stores long-lived parent R2 credential material and one
`LIBRESBX_RESTIC_MASTER_KEY` in Worker secret storage. The secret is exactly 64
lowercase hexadecimal characters encoding 32 CSPRNG bytes. Setup also stores
the non-secret `LIBRESBX_RESTIC_MASTER_KEY_ID`, defined as lowercase hex
SHA-256 over the ASCII bytes
`libresbx/restic/master-key-id/v1\0` followed by the raw 32-byte master key.
Gateway startup and `diagnose` compare the configured ID with the secret before
any repository mutation, so accidental key replacement fails closed.

The gateway generates one immutable ASCII lowercase sandbox ID matching
`[a-z0-9][a-z0-9-]{0,62}`. That exact byte string is both the final component
of `restic/v1/<sandbox-id>/` and the KDF input; slashes, dots, percent escapes,
Unicode, case folding, empty IDs, and user-selected IDs are impossible.
Restic KDF contract `1` is:

- IKM: the raw 32-byte master key;
- HKDF-SHA256 salt: UTF-8 `libresbx/restic/hkdf-salt/v1`;
- info: UTF-8 `libresbx/restic/password/v1`, one NUL byte, then the ASCII
  sandbox ID;
- output: 32 bytes encoded as unpadded base64url and passed as the Restic
  password.

The required test vector uses master key
`000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f`
and sandbox ID `sandbox-123`, producing key ID
`bc868ea8db836e341ff1e7967e4d2d5bc35347d8009454f5ca338ddeda54057b`
and Restic password `kK1KHICZeCtGOOvXh-dXeoanVk0d1JK6-k4f3ySHHfg`.

For each repository operation the Worker uses Cloudflare's documented local
JWT-signing flow with the parent R2 access-key ID/secret and a pinned `jose`
dependency; it does not require a general Cloudflare API token. The issued
credential has `object-read-write`, the exact
local-signing claim `paths: { prefixPaths:
["restic/v1/<sandbox-id>/"] }`, and the provider maximum seven-day TTL. The
container receives the derived password and temporary access-key ID, secret,
and session token only in the gateway-launched Restic process environment.
LibreSBX and the gateway never write them into the workspace, catalog, logs,
diagnostics, or dry-run output.

This deliberately does not hide a sandbox's own repository credential from
the guest. The guest may copy or exfiltrate its stable derived password and
expiring prefix credential, including writing them into its workspace; that is
accepted because it already controls every file and object in that one
guest-owned persistence area. Such access does not expand its authority over
host state, gateway secrets, or other sandboxes. `rm` immediately sweeps the
prefix but remains visibly `deleting` until the bounded post-expiry alarm
performs a final empty-prefix proof; the deletion and cost documentation states
this window. The first version uses R2's coarse
`object-read-write` scope rather than a bespoke SigV4 re-signing proxy or
per-message policy. Master-key rotation/rekey is deferred; deployments must
retain a secure copy of the configured master key because losing or changing
it makes existing repositories unrecoverable.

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

Persistence egress is a trusted lifecycle transition, not guest networking.
Only after writer-active process groups and launch-capable reservations are
quiescent and the checkpoint gate has closed new admission may the gateway replace
`--no-net` denial with an exact R2-endpoint allow rule, launch the image-owned
Restic process, and wait for its terminal result. It restores `--no-net` denial
before releasing the checkpoint gate or starting any later untrusted process.
Restore follows the same rule before the first untrusted process starts.
Failure to reapply denial keeps the sandbox unavailable and never reports
durable workload success.

The provider cannot prove that an untracked OS-detached guest process does not
survive outside the recorded process group. Such processes are unsupported and
could share only this temporary exact-R2 endpoint window and the same
guest-owned prefix credential; they gain no access to another prefix, host
state, gateway secret, or general Internet egress. This limitation is
documented instead of adding a credential proxy or a second runtime.

For built-in agent API-key isolation, the deployment may store
`LIBRESBX_OPENAI_API_KEY` and `LIBRESBX_ANTHROPIC_API_KEY` as Worker secrets.
During a matching active agent workload, the outbound handler reads the
relevant Worker secret and injects it only at the contract-approved HTTPS
host, port, and header. It strips guest-supplied authorization, denies or
revalidates redirects, and verifies container identity plus membership in the
active-session map on every request. The material never enters Coordinator storage, guest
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
SDK-compatible tag and immutable digest. The owned
`cloudflare-gateway/Dockerfile` installs an exact Restic release whose
architecture-specific official digest is committed in
`cloudflare-gateway/restic-checksums.json` and verified during the image build;
runtime download, self-update, `latest`, unpinned `npx`, and update-on-deploy
are forbidden. Authenticated preflight returns the exact LibreSBX gateway protocol,
SDK version, container build/image digest, Restic version/repository format,
RPC mode, operations, outbound-interception support, R2 temporary-credential
capability, fixed instance class, `limits.subrequests = 50000`, and
stream/frame limits. The host compares required values exactly before source
upload or sandbox acquisition.

## Simplicity Case

- **Required seam:** A real second provider requires one application boundary;
  the local adapter remains the only place that understands Microsandbox.
- **Required gateway additions:** The stock bridge lacks authoritative
  LibreSBX inventory and durable workspace ownership. One catalog, one current
  Restic snapshot pointer, an active-session map, and one short checkpoint gate
  fill those gaps.
- **Restic on R2 rather than full SquashFS copies:** Cloudflare sandboxes lose
  local filesystem state after sleep. Restic supplies an off-the-shelf,
  encrypted, content-defined incremental filesystem backup over R2's
  S3-compatible API and avoids uploading a full `/workspace` image after every
  mutation. A reproducible informational benchmark records cold
  backup/restore behavior against the SDK SquashFS baseline, including long
  repository histories, without deferring the chosen architecture to Group 7.
- **Simple credential delegation:** One gateway master key deterministically
  derives unique repository passwords; temporary prefix-scoped R2 credentials
  use the provider's `object-read-write` role. This avoids per-sandbox secret
  records and a SigV4 proxy while containing each guest to its own persistence.
- **No bespoke recovery system:** Revision preconditions prevent stale writes;
  inventory exposes the durable outcome; uncertain command responses are never
  replayed. Deletion tombstones plus the Coordinator's single
  earliest-deadline alarm are required to outlive guest-visible temporary write
  credentials; fixed tombstone/object batch limits keep this within the
  existing catalog rather than creating a cleanup service.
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
| 5 | The gateway owns remote inventory, active state, fixed class, and current Restic snapshot. | A host shadow database would drift and prevent use from another host. |
| 6 | Stream one bounded conventional tar or Git artifact over RPC. | RPC removes the earlier 32 MiB file limit; chunks and delta caches are unnecessary. |
| 7 | Keep one current Restic snapshot in a per-sandbox R2 prefix; benchmark it against the SDK SquashFS baseline. | Restic avoids repeated whole-workspace uploads while retaining an off-the-shelf encrypted format; actual cold R2 performance remains measured rather than assumed. |
| 8 | Implement the integrated provider-neutral detachable-session contract with concurrent native SDK sessions, bounded gateway-canonical records, and one exclusive lifecycle gate without automatic workload replay. | This preserves local-msb multi-terminal/detach/attach workflows while keeping Restic scans, restore, stop, and remove quiescent without a Cloudflare-only UX or operation journal. |
| 9 | Stop skips backup when the current workspace revision is already durable; remove immediately sweeps the exact R2 prefix and the Coordinator's single earliest-deadline alarm finalizes bounded tombstone batches after credential expiry, multipart abort, and a one-hour guard. | This avoids duplicate stop I/O and makes ordinary deletion truthful without a separate cleanup service; deliberate external expiry-boundary writes remain an accepted guest-owned limitation. |
| 10 | The instance class is fixed in the gateway deployment. | Cloudflare class is deployment configuration; routing classes per sandbox adds a scheduler with no v1 requirement. |
| 11 | Support API-key forwarding only from optional Worker secrets. | It preserves the guest boundary without durable credential state; OAuth remains a separate feature. |
| 12 | Fail unsupported local-only capabilities before remote acquisition. | Silent degradation would misrepresent the requested environment. |
| 13 | Never fall back to local execution. | Remote location is an explicit user decision. |
| 14 | Derive each Restic password under byte-exact KDF contract `1` and use Cloudflare's local-signing flow to give Restic temporary `object-read-write` credentials scoped to `restic/v1/<sandbox-id>/`. | The guest already owns the persisted workspace; prefix isolation preserves least authority without a broad API token, credential proxy, or per-sandbox secret database. |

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
`R2_SECRET_ACCESS_KEY`, `LIBRESBX_RESTIC_MASTER_KEY`, and optional agent
API-key secrets. Its deployment sets `CLOUDFLARE_ACCOUNT_ID`,
`BACKUP_BUCKET_NAME`, and the non-secret
`LIBRESBX_RESTIC_MASTER_KEY_ID`. Temporary credentials use R2's maximum
seven-day TTL so a long backup is not cut off merely to narrow access to
guest-owned data.
Wrangler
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
bucket without age-based lifecycle deletion on the live `restic/` prefix;
checkout/commit verification; the pinned Node toolchain, Restic
binary/checksum, and `npm ci`; committed Wrangler/container deployment and
bindings; gateway/R2/master-key secret creation and secure backup; optional
agent secrets; origin/client-key configuration; `diagnose`; local-only
dry-run; and a first sandbox. Upgrade checks out the exact intended commit (or
its matching tag after release), uses the committed lockfile/image digest,
preserves the existing Restic master key, applies the declared Durable Object
migration, and requires compatible `diagnose` output before further use.

Missing or invalid origin/key, TLS failure, protocol/image mismatch, missing R2
binding/temporary-credential capability/master key, and unsupported options
each fail with one concise what/why/next message and state that no sandbox
launched and local was not used. Normal workloads otherwise return the
provider-observable exit status.

## Support, Inspection, and Failure UX

| Surface | Cloudflare behavior |
|---------|---------------------|
| Isolated Git workspace, unpublished commits, `--git-seed-mode` | Supported through existing seed/return policy and streamed transfer. |
| Non-Git directory, `--disable-git-isolation`, saved/CLI `bind` | Rejected before network activity; initialize/commit Git or select `local`. |
| `ro-bind` | Supported as a bounded snapshot copied into the guest, not a live host path. |
| `env`, autostop/keepalive, `--new`, `--name`, `--force` | Supported with normalized lifecycle semantics. |
| `--detachable`, `sessions`, `attach` | Supported through the integrated provider-neutral contract and native Cloudflare sessions; every live session keeps the sandbox active. |
| `--cpus`, `--memory`, or saved resource values | Rejected; change the fixed gateway deployment class or select `local`. |
| Built-in Codex/Claude templates | Supported by pinned image preparation, guest login/explicit guest env, or optional deployment API-key interception. Host OAuth projection is out. |
| Custom template `COPY`, `RUN`, `ENV`, `ENTRYPOINT` | Supported after provider-neutral validation and streamed inputs. |
| Template `FROM`, raw image selector, guest image build | Rejected; bake trusted dependencies into the gateway image or select `local`. |
| Terminal text/native or bracketed paste | Supported as uninterpreted PTY bytes. |
| Enhanced host image/file paste helper | Not installed for Cloudflare; a qualifying agent PTY still launches and raw Ctrl+V is forwarded. Use `cp` from the host or select `local`. |
| `--disable-credential-isolation` | Rejected; use isolated Worker-secret forwarding, explicit guest env/login, or `local`. |
| `--no-net` | Supported through provider-native outbound controls; after guest quiescence only the trusted Restic process receives temporary exact-R2 egress, which is removed before later guest work. |
| Advanced outbound rules and public ports/tunnels | Out; no option is silently ignored. |

Any unsupported saved directive blocks before network activity and identifies
its config path/line, why Cloudflare cannot preserve it, and an exact
alternative.

Cloudflare dry-run is entirely local: no DNS, TLS, auth, upload, acquisition,
or mutation. It renders provider, normalized non-secret origin,
sandbox/workspace identity, “deployment-defined” instance class and durable
Restic persistence,
keepalive/autostop, network intent, template steps, streamed inputs, optional
credential placements without values, and would-be gateway operations. It
directs users to `diagnose` for live class/persistence capabilities.

Cloudflare `diagnose` is authenticated and read-only. It checks origin
normalization, TLS/certificate, Bearer auth, exact protocol/SDK/image/RPC
manifest, pinned Restic version/repository format, outbound interception, R2
binding and temporary-prefix-credential capability, master-key presence, fixed
instance class, and stream/frame limits. It performs zero sandbox acquisition,
restore, upload, session admission, or mutation and prints exact remediation.

When Cloudflare is selected, human `ls` uses compact `NAME`, `STATE`, `CLASS`,
`DURABLE`, and `ACTIVE` fields. Its JSON rows
contain `name`, `provider`, `workspace`, `state`, `instance_class`,
`created_at`, nullable `backup` (`revision`, `snapshot_id`, `durability`),
`active_session_count`, nullable `lifecycle_gate`, and nullable `git_dirty`.
A bounded session-list route returns at most 256 records and 1 MiB encoded
data, with each display field limited to 4 KiB and at most 256 provider
reconciliations, matching the provider-neutral contract. Each record contains
(`session_id`, nullable `process_id`, bounded `command`, `kind`, `started_at`,
`state`, `attached`, nullable `terminal_id`, nullable `exit_status`, and
nullable `pending_sync`) for attach and diagnosis. These values come from gateway
reconciliation with Cloudflare; no host cache participates in their truth.
`state` remains `deleting` through the recorded credential-expiry boundary
until the alarm's final bounded prefix sweep proves it empty.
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

Current `main` at revision time (`23996c14fbb91215212572b26dce305e97b732f3`)
contains the approved but not yet integrated `extensible-sync-integrations`
and `provider-neutral-detachable-sessions` wishes. Cloudflare execution waits
for both: the former supplies shared `sync` lifecycle/failure precedence, and
the latter supplies normalized bounded session records, `--detachable`,
`sessions`, `attach`, attachment/liveness distinctions, and lifecycle
accounting. The Cloudflare adapter implements that contract with native SDK
sessions and keeps the gateway/provider canonical.
Cloudflare OAuth, paste, and advanced network parity are explicitly deferred
follow-ups and may depend on their respective wishes after those integrate.

## Delivery Decomposition

This remains one end-to-end wish because neither an unused provider abstraction
nor a standalone gateway gives users the requested launch experience. Work is
split into seven independently reviewed groups:

1. provider-neutral application boundary and unchanged local adapter, after
   the approved synchronization and detachable-session wishes are integrated;
2. pinned gateway protocol, authentication, minimal catalog, and fixed-class
   authority;
3. Sandbox SDK command/file/PTY transport and active-session reconciliation;
4. pinned Restic-on-R2 durability, credential-free local SquashFS comparison
   harness/baseline, stop/restore, and repeatable prefix removal;
5. built-in-agent Worker-secret interception with optional deployment secrets;
6. Cloudflare host client, workspace/Git transport, CLI/config/management,
   offline policy, and fake-gateway end-to-end tests;
7. deployment/upgrade/decommission docs, CI/package gates, real-Cloudflare
   lifecycle proof, and the identical benchmark harness rerun on real R2 with
   recorded production evidence.

Groups 2–5 form small gateway slices; Groups 3 and 4 build on Group 2, and
Group 5 builds on Group 3. Group 1 starts only after
`extensible-sync-integrations` and `provider-neutral-detachable-sessions` are
integrated and their exact commits are recorded.
Group 6 depends on Groups 1–5; Group 7 depends on Group 6. Each group must pass
its review before the next wave, and the feature is not integrated in a partial
state.
Documentation includes a first-run tutorial; upgrade, key preservation,
gateway-key rotation, provider
switch, uncertain-result inspection, and decommission how-tos; complete CLI,
config, environment, output, error, and support reference; and explanation of
trust, guest-owned persistence, sleep restoration, Restic retention/pruning,
master-key loss, and cost.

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
| 2 | Sandbox SDK/toolchain/Restic APIs and images evolve. | High | Pin SDK/Wrangler/Node/image digest and Restic version/checksum; authenticate exact capability preflight before upload/acquisition. |
| 3 | A response can be lost after a command or Restic snapshot publication. | High | Require inspected revision, CAS the snapshot pointer, retain the prior snapshot before publication, expose the resulting revision, and never replay a workload automatically. |
| 4 | Interrupted backup/prune, guest tampering, or prefix deletion can retain data or make the guest-owned repository unrestorable. | High | Serialize Restic operations, restore only the catalog snapshot, retry maintenance, scope credentials to one prefix, immediately sweep on remove, retain one visible tombstone through credential expiry, and use one bounded final-sweep alarm. |
| 5 | Loss or replacement of the Restic master key makes existing repositories unrecoverable. | High | Store it as a Worker secret, derive per-sandbox keys without catalog storage, require an operator-held secure backup, and defer rotation until a designed rekey workflow is required. |
| 6 | Credential interception can drift or an allowed upstream can reflect a secret. | High | Pin exact hosts/ports/headers; strip guest auth; validate redirects and active identity; keep secrets only in Worker secret storage; document reflection limitation. |
| 7 | Cold Restic restore or pruning may degrade after many backups relative to SquashFS. | Medium | Record and publish identical informational local and real-R2 benchmarks at 1, 10, 100, and 1,000 mutations, including backup/restore time, transferred bytes, repository size, and retention time. V1 keeps `--max-unused unlimited`; measured need for a different architecture returns to design rather than silently changing this wish. |
| 8 | Initial transfer and Git exchange are slower than local copy. | Medium | Stream one bounded artifact with progress; add no chunks/cache/delta protocol until measured. |
| 9 | Keepalive, fixed instance class, R2, Workers, and egress incur cost. | Medium | Keep local default, require explicit selection, expose live configuration in diagnose/inventory, document cost, and omit warm pools. |
| 10 | Live binds and non-Git directories cannot be equivalent remotely. | Medium | Scope v1 to isolated Git workspaces and reject unsupported requests before network activity. |
| 11 | Two or more clients run sessions in one sandbox, or race to attach one terminal, while lifecycle work needs quiescence. | Medium | Keep gateway/provider session state canonical, admit distinct sessions concurrently, serialize one-terminal attachment with generation-checked frames, and serialize only checkpoint/restore/stop/remove behind the lifecycle gate. |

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
- [ ] `ls`, selection, reuse, `--new`, `exec`, `sync`, `stop`, `rm`, `cp`,
  `sessions`, and `attach` use the single-tenant provider-authoritative
  catalog and the integrated provider-neutral session contract.
- [ ] Interactive sessions preserve raw bytes, resize, input, and
  provider-observable exit code; no exact Cloudflare signal provenance is
  claimed.
- [ ] A workspace above 32 MiB transfers as one bounded RPC stream; import
  preserves Git symlinks without following them and rejects hardlinks, special
  files, traversal, and limit violations; returned Git enters only a private
  host file and existing trusted-Git fsck/refspec/atomic-ref handling.
- [ ] Multiple exec and PTY sessions can run concurrently in one sandbox with
  independent shell state and a shared filesystem/process space;
  `--detachable`/`sessions`/`attach` preserve the shared selector and
  attachment/liveness semantics, simultaneous multi-client attachment remains
  out, every live session holds keepalive, and no single-workload lock
  serializes ordinary use.
- [ ] Session admission/inventory enforce the inherited maximums of 256
  records, 1 MiB encoded inventory, 4 KiB per display field, and 256
  reconciliations; bound violations fail without losing canonical state.
- [ ] Deterministic admission tests cover a crash in `starting`, a crash after
  the one-winner keepalive preparation and `launching` grants, concurrent
  duplicate-token callers, exact custom-ID process adoption, absent-process
  uncertainty without replay, the PTY ready boundary, and fresh-host
  reconciliation.
- [ ] Attachment tests cover two racing attaches, unique generations,
  ready/heartbeat state, 90-second stale replacement, per-frame rejection of
  old input and output, proxy/WebSocket revocation, and an old close arriving
  after a newer attach; attach never adds a session or advances the workspace
  revision.
- [ ] Parametrized tests prove `sessions`, `attach`, `sync`, `exec`, managed
  `run`, `stop`, and `rm` each perform bounded gateway/provider reconciliation
  before their own decision.
- [ ] A terminal detachable session becomes bounded `ended-pending-sync`
  rather than disappearing; eligible host sync clears it, unavailable trusted
  host context leaves it visible, and explicit force/discard resolves it.
  Pending sync does not count as a Restic writer but prevents autostop,
  keepalive release, and ordinary destructive completion.
- [ ] Keepalive enablement succeeds before the first workload launch grant;
  preparing/live/unknown/pending-sync states retain it. After checkpoint,
  sync/discard, and attachment clear, a short lifecycle gate blocks preparation
  and launch while a second zero-state reconciliation and the provider restore
  call complete. Admission resumes only afterward, and any waiting admission
  re-enables keepalive before launch; enable/restore failures remain visible
  and retryable.
- [ ] A deterministic policy-ordering test pauses the provider restore call
  after its zero-state reconciliation and races a new admission. The admission
  remains `starting` until restore completes, then enables keepalive before
  launch, so the final provider policy is keepalive-on while work is active.
- [ ] Race tests place `starting` and `preparing` reservations against the
  final-writer checkpoint transition: reservations block gate acquisition,
  gate ownership blocks admission and the `preparing` to `launching` CAS, and
  no provider call or workspace revision advance occurs inside the gate.
- [ ] A mutating session marks the workspace dirty. A session ending while
  another writer remains returns its process result without claiming
  durability; when the writer-active set reaches zero, admission closes
  briefly and Restic verifies a
  snapshot ID before revision-CAS publication. Failure retains the prior
  snapshot and response loss never causes workload replay.
- [ ] Restic backup begins only after every recorded foreground process and
  tracked process group is terminal; a live descendant remains active, force
  terminates all tracked groups and still attempts a checkpoint, and
  untracked OS-detached writers are unsupported rather than a reason to skip the
  best-effort backup.
- [ ] Sleep or stop followed by reuse restores the catalog's exact Restic
  snapshot into a fresh workspace; stop performs no duplicate backup when that
  workspace revision is already durable.
- [ ] Each sandbox repository uses only `restic/v1/<sandbox-id>/`; the gateway
  derives its password under byte-exact KDF contract `1` and supplies Restic
  seven-day temporary `object-read-write` R2 credentials with exact
  `paths.prefixPaths` scope for that prefix; fake and real-R2 tests prove
  own-prefix success and exact sibling list/get/put/delete `403 AccessDenied`
  responses.
- [ ] The derived password and temporary R2 values may be visible to that
  sandbox, which may persist or exfiltrate them; LibreSBX/gateway code never
  writes them into workspace, catalog, logs, diagnostics, or dry-run, and they
  cannot authorize another prefix or expose the gateway master key.
- [ ] Master-key format/entropy, non-secret key-ID verification, identifier
  grammar, prefix mapping, HKDF salt/info/output encoding, and the published
  test vector are contract-tested; sibling IDs cannot collide.
- [ ] Retention preserves the exact catalog snapshot, forgets all others, runs
  `prune --max-unused unlimited`, retries failed maintenance at later
  durability boundaries, and never uses age-based R2 lifecycle deletion on a
  live prefix.
- [ ] Stop/remove preserve active-session refusal and force-all behavior after
  PTY disconnect; `stop --force` checkpoints after termination and reports a
  failed save without claiming durability; remove immediately sweeps only that
  sandbox's prefix and remains
  visibly `deleting` through maximum credential expiry plus a one-hour guard,
  aborts exact-prefix incomplete multipart uploads, and requires a later empty
  object and incomplete-upload confirmation before deleting the tombstone.
- [ ] `wrangler.jsonc`, capability preflight, and static tests require exactly
  `limits.subrequests = 50000`; the alarm's 16 tombstones times 1,000
  individual aborts plus 48 list/batch-delete requests is capped at 16,048 and
  fails validation if either bound drifts above the configured limit.
- [ ] Deterministic fake-clock tests prove the alarm schedules its nine-minute
  heartbeat before any R2 call, applies 15-second request aborts, starts no new
  work after eight minutes, advances cursors only after success, resumes after
  simulated hard termination, and overwrites the heartbeat correctly on
  normal completion.
- [ ] The Coordinator's one alarm slot always preserves/schedules the earliest
  tombstone deadline, processes at most 16 due tombstones plus one
  1,000-object page and one 1,000-multipart-upload page per tombstone,
  immediately reschedules remaining due work, otherwise schedules the next
  future deadline, and explicitly reschedules failures/restarts.
- [ ] Multiple tombstones with different deadlines, a later `rm`, object and
  multi-page multipart pagination, multipart abort failure/restart, upload
  completion at the expiry boundary, strict sibling isolation, the post-expiry
  guard, and no early record deletion pass deterministic tests.
- [ ] A secret-gated real-R2 test creates/lists incomplete uploads under the
  target and sibling prefixes, runs target cleanup, proves target abort and
  sibling survival, exercises completion at the expiry boundary, and then
  explicitly removes the sibling fixture during test teardown.
- [ ] Surviving active-session entries reconcile from their recorded provider
  processes: live stays writer-active, terminal detachable work becomes
  pending-sync, unknown remains uncertain/force-only, and a deadline alone
  never clears it; the final writer transition acquires the checkpoint gate
  exactly once.
- [ ] Cloudflare rejects CPU/memory requests before network activity; dry-run
  labels class/persistence deployment-defined; diagnose and inventory show
  exact deployed values.
- [ ] `--no-net` denies public guest egress before execution; only after
  all-writer quiescence does the gateway temporarily allow the exact R2
  endpoint for the image-owned Restic process, and denial is restored before
  gate release or any later untrusted process. Restore applies the same
  pre-workload transition.
- [ ] Documentation states that unsupported untracked OS-detached processes may
  share the temporary exact-R2 window and their own prefix credential but gain
  no sibling-prefix, host, gateway-secret, or general Internet authority.
- [ ] Optional OpenAI/Anthropic deployment secrets never enter guest state,
  Coordinator storage, backup, logs, diagnostics, or dry-run and reach only
  exact approved HTTPS destinations/headers during a matching active session;
  host OAuth is not claimed.
- [ ] The gateway key never appears in saved config, argv, logs, diagnostics,
  dry-run, or exception text.
- [ ] Origin validation rejects plaintext, userinfo, query, fragment,
  redirects, certificate/hostname failure, and cross-origin authorization;
  stateful routes authenticate before body processing.
- [ ] Lockfile/toolchain/base-image digest, Restic version/checksum/repository
  format, and authenticated capability manifest pin one compatible
  SDK/image/RPC/persistence contract; mismatch fails before upload or
  acquisition; the architecture-specific Restic digest is committed and
  the owned Dockerfile verifies it during build, runtime download/self-update
  is absent, and static provenance plus image-build gates enforce this.
- [ ] Wrangler exposes exactly `SANDBOX`, `COORDINATOR`/`Coordinator` with its
  migration, and `BACKUP_BUCKET`; production backup preflight validates
  matching `CLOUDFLARE_ACCOUNT_ID`, `BACKUP_BUCKET_NAME`,
  `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`,
  `LIBRESBX_RESTIC_MASTER_KEY`,
  `LIBRESBX_RESTIC_MASTER_KEY_ID`, and locally signed temporary prefix
  credentials without a general Cloudflare API token.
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
  Git refs, revision conflicts, Restic initialization/locks/publication/
  retention/prefix-delete failures, truncation, disconnects, timeouts,
  concurrent clients and sessions, lifecycle gating, partial deletion, and no
  fallback.
- [ ] A reproducible harness compares Restic with the SDK SquashFS baseline
  locally and on real R2 after 1, 10, 100, and 1,000 mutations, recording cold
  backup/restore wall time, transferred bytes, repository/object size, and
  forget/prune time; the informational results and fixed v1 prune policy are
  documented without making Group 7 an architecture-selection gate.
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
- **Reviewed content SHA-256:** `5d7667e28b9afb101ea6d077f0d0f4b2d14f088ee0954899558a5d1250cb7c30`
- **Reviewer:** /root/cloudflare_design_review
- **Reviewed at:** 2026-07-29T04:09:04.000Z
<!-- genie-design-review:end -->
