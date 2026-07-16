# Agent Guidance

## Scope discipline

Keep implementations close to the feature the user actually requested. Prefer
the simplest conventional design that satisfies the stated threat model and
user experience.

Before introducing a new subsystem, protocol, artifact format, package builder,
trust database, daemon, or recovery framework, stop and check whether an
off-the-shelf component or a smaller design already solves the requirement. Do
not turn integration work into infrastructure development without an explicit
user decision.

Treat feature creep as a correctness problem. During planning and after each
execution group, compare the work against the original request and remove
requirements that are merely interesting, theoretically stronger, or useful
for a possible future product. Security hardening must be proportional to the
actual trust boundary and must not silently replace a usable first version with
a bespoke platform.

For the KVM backend specifically, use a configurable off-the-shelf bootable
image cached by digest. Do not build Ubuntu from individual packages or add
custom repository rollback machinery as part of the KVM engine.
