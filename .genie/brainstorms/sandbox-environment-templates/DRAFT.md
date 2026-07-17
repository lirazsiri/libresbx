# Sandbox Environment Templates — Brainstorm Draft

## Seed

LibreSBX needs a reusable way to select a prepared sandbox environment across
project boundaries. A template may contain skills and frameworks such as Genie,
but LibreSBX must not know what Genie is or hardwire any framework-specific
installer, version, health check, flag, or lifecycle.

## Problem

The current KVM backend has one built-in image and agent bootstrap path, while
users need named, reusable environment definitions that can supply different
skills, tools, and setup behavior to different projects without repeating
manual guest setup.

## User Intent Captured

- Templates are the primary abstraction; Genie is only an example template.
- LibreSBX should ship sensible defaults.
- A user should be able to add non-default templates and select one for a
  particular project.
- The same user template should work across repositories without copying its
  definition into each repository.
- The design should be general enough for future skills/frameworks without a
  framework registry or a new hardcoded flag per tool.

## Ground Truth

- Microsandbox 0.6.6 already accepts digest-addressed OCI images, named
  persistent sandboxes, `--script-path`, `--copy-file`, `--copy-dir`, mounts,
  environment, labels, and `msb exec` workdir/environment controls.
- LibreSBX already derives a managed persistent sandbox identity from the
  effective image, project, projections, policy, agent, and resources.
- Microsandbox does not expose a first-class composable project-template
  catalog in its current CLI; `msb install` creates a command alias, not an
  inheritable environment definition.
- Dev Container Templates and Features are established OCI-distributed
  standards. Templates scaffold project `devcontainer.json` files, while
  Features are self-contained install units consumed by a supporting tool that
  builds/configures a dev container. Full compatibility would introduce that
  build/translation surface rather than map directly to the current thin
  Microsandbox adapter.

## Scope

### IN

- A named template selection in CLI/project configuration.
- Built-in defaults plus user-global and explicit project-local templates.
- One-parent template inheritance with deterministic resolution and merge
  rules.
- A configurable off-the-shelf OCI image pinned by digest.
- Self-contained template assets privately copied into declared guest
  destinations using Microsandbox's native copy primitives.
- Template-owned preparation scripts registered through Microsandbox's native
  script mechanism and executed generically before the workload.
- A resolved-template content digest in the managed sandbox identity so changed
  template content selects a fresh persistent guest.
- Dry-run output that names template source, parent chain, digest, image,
  copies, and preparation scripts without executing them.
- Clear trust rules: templates are executable code; selection must be explicit,
  paths cannot escape a template root, and no implicit host-home mirroring or
  credential bundling occurs.

### OUT

- Any Genie-specific production path, installer, version, flag, or health
  check.
- Building images, kernels, root filesystems, or package repositories inside
  LibreSBX.
- A remote template registry, downloader, cache, signature database, or update
  daemon in the first version.
- Full Dev Container specification/Feature implementation or a Docker/BuildKit
  dependency.
- Multiple inheritance, arbitrary template graphs, condition languages, package
  dependency solving, or per-framework reconciliation protocols.
- Treating mutable sandbox snapshots containing user state or credentials as
  the canonical cross-project template format.
- Silent access to arbitrary files outside the selected self-contained template
  root.

## Options

### A. Native LibreSBX environment profiles (recommended)

A template is a small self-contained directory containing one profile file and
optional scripts/assets. The profile reuses LibreSBX's directive style and maps
directly to existing Microsandbox primitives:

```text
template.libresbx
scripts/prepare.sh
files/skills/...
```

Illustrative profile:

```text
extends builtin:default
image node@sha256:<digest>
prepare scripts/prepare.sh
copy files/skills /root/.agents/skills
```

Resolution namespaces are explicit rather than search-path dependent:

- `builtin:default` — packaged, reviewed defaults preserving current behavior.
- `user:<name>` — `$XDG_CONFIG_HOME/libresbx/templates/<name>/` for reuse across
  projects on one host.
- `./relative/path` — an explicit project-local template root.

Only one parent is allowed. Scalars such as `image` are inherited and may be
overridden; copy and preparation entries apply parent-first; ambiguous duplicate
destinations/names fail instead of silently overriding. Referenced paths must
remain inside their template root. The canonical parent chain, profile bytes,
and referenced asset bytes form the template digest included in the sandbox
identity.

Preparation is generic: LibreSBX invokes named template scripts, not installers
for known frameworks. An example `user:genie` template can install/check Genie,
copy desired skill bundles, or call any supported tool without changing
LibreSBX. Scripts should be noninteractive and idempotent because they may be
re-run to finish or verify preparation before a workload.

**Benefits:** smallest code that satisfies cross-project reuse; maps one-to-one
to Microsandbox; no image builder, registry, or framework API; clean identity
replacement when template content changes.

**Costs:** a small LibreSBX-specific profile convention; local templates are not
automatically portable between hosts until an explicit distribution story is
added.

### B. OCI image aliases only

Treat each template as a named alias for a prebuilt digest-pinned OCI image and
ordinary sandbox policy. All frameworks and skills are prepared outside
LibreSBX and already exist in the image.

**Benefits:** strongest reproducibility, fastest first workload after pull,
standard OCI distribution, almost no runtime provisioning logic.

**Costs:** every skill/framework change requires an external image build and
publish pipeline; project-private skills and client-specific integration are
awkward; making LibreSBX build those images would violate the repository's thin
adapter constraint.

**Best use:** teams that already publish trusted development images. This should
remain a supported template shape, not the only shape.

### C. Dev Container Template/Feature compatibility

Accept `devcontainer.json`/OCI Feature references and rely on the Dev Container
ecosystem for reusable tool installation.

**Benefits:** established authoring/distribution model, large feature ecosystem,
and cross-tool portability.

**Costs:** Templates scaffold project files rather than provide runtime
inheritance; Features require a supporting tool to build/configure an image;
the specification carries Docker-oriented merge, privilege, mount, user, and
lifecycle semantics that do not map cleanly to Microsandbox. Full support would
bring a builder or a large compatibility subset into LibreSBX.

**Best use:** a later adapter or importer after the native template contract is
proven and real users need Dev Container interoperability. Do not claim spec
compatibility for a partial translation.

### D. Prewarmed Microsandbox snapshots

Prepare a guest manually, stop it, and reuse/export its snapshot as a template.

**Benefits:** captures expensive installation work and can start from fully
prepared state.

**Costs:** snapshots are opaque mutable state, can accidentally contain
credentials/session history, are harder to review/diff, and need explicit
portability and provenance rules. They are a cache/optimization, not a good
declarative source of truth.

**Best use:** a future local acceleration layer derived from a reviewed template,
behind a measured cold-start requirement.

## Recommended Direction

Choose Option A as the authoring and inheritance contract, allow Option B as a
template's image-only form, and defer C/D. The first version should resolve only
local built-in/user/project sources. A future distribution layer can package the
same self-contained directory as an OCI artifact without changing its internal
contract, but that work requires a separate trust/cache wish.

The template chain is configuration inheritance, not VM-state inheritance. A
project selects exactly one leaf template; `.libresbx` continues to own
per-project runtime policy (network, binds, resources, environment) on top of
the resolved template. Template content changes select a new sandbox identity
rather than mutating or reconciling an old guest through a custom recovery
system.

## Simplicity Gate

- **Simplest complete design:** explicit template selection, one parent, one
  digest-pinned image, self-contained copies/scripts, and content-addressed
  sandbox identity using Microsandbox's existing primitives.
- **Justified additions:** three explicit source namespaces satisfy defaults,
  cross-project reuse, and project-specific needs; content hashing is required
  so persistent guest reuse cannot ignore changed template inputs.
- **Deferred triggers:** remote OCI distribution after templates must be shared
  across hosts/teams; Dev Container adapter after users supply real existing
  Features; snapshots after measured preparation latency is unacceptable.
- **Complexity removed:** no multiple-inheritance DAG, resolver registry,
  package solver, framework adapter API, daemon, updater, image builder, trust
  database, or rollback protocol.

## Risks & Open Decisions

- **Preparation phase:** decide whether scripts run every enabled launch
  (simplest repair semantics, requires idempotency) or use one native readiness
  label and rerun only after incomplete first preparation.
- **Merge semantics:** validate that parent-first append plus fail-on-collision
  is sufficient; do not add remove/override directives without a concrete case.
- **Template authority:** project-local template code is repository-controlled
  and runs inside the guest with the same project/credential reach as the
  workload; docs/dry-run must make that trust transition explicit.
- **Content hashing:** recursive asset hashing may be noticeable for large
  bundles; first version should cap template bundle size rather than add a cache.
- **Portability:** user templates may assume image-specific tools; templates
  must declare their image and fail clearly when preparation prerequisites are
  absent.
- **Secrets:** template bundles cannot contain or request raw secret values;
  existing Microsandbox secret references remain separate runtime policy.

## Criteria Seed

- [ ] A project can select `builtin:default`, a named user template, or an
  explicit project-local template without any framework-specific LibreSBX code.
- [ ] A user-defined Genie example works solely through generic image,
  preparation-script, and private-copy entries.
- [ ] One-parent inheritance resolves deterministically; cycles, missing
  parents, path escapes, unpinned images, and copy/script collisions fail before
  Microsandbox acquisition.
- [ ] Equivalent resolved template content yields the same identity across
  projects except for existing project-specific identity inputs; changed
  profile/script/asset bytes select a new identity.
- [ ] Disabled/default behavior remains equivalent to the current KVM backend.
- [ ] Dry-run explains exactly what template code and assets will enter/run in
  the guest without executing, copying, pulling, or exposing secrets.
- [ ] No template mechanism builds an image, imports broad host homes, or adds a
  framework registry/protocol.

## WRS

WRS: `████████░░ 80/100`

- Problem ✅
- Scope ✅
- Decisions ░
- Risks ✅
- Criteria ✅
