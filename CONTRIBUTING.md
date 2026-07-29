# Contributing

## Synchronization-hook fixtures

Changes to `sbx sync` or `sync-hook` handling should keep the examples in
`tests/fixtures/sync_hooks` executable and covered by focused tests. The shell
and Python examples are standalone authoring references; the Genie-shaped
fixture deliberately models generic repeated plan/merge/apply rounds without a
LibreSBX import or integration-specific reconciliation state.

Preserve these contracts:

- Hooks run sequentially in configuration order, with their CWD set to the
  canonical host project. They are eligible only for a managed isolated Git
  workspace, not live, non-Git, unmanaged, detached, or background work.
- The hook, generated wrapper, executable, and configuration are trusted host
  state. The guest and guest-derived files, output, and diagnostics are
  untrusted guest data.
- `LIBRESBX_GUEST_EXEC` followed by exact guest argv is the only hook interface
  to guest operations. Keep provider details out of hooks and examples.
- Copy operations stream over stdin/stdout. Hooks own validation, temporary
  files, atomic publication, idempotent convergence, and retry behavior.
- Built-in synchronization and hooks are not globally atomic. A failure can be
  partial, stops later hooks, and can retain earlier effects. Detached or
  surviving background work is unsupported.

Run the focused documentation, packaging, and real synchronization-hook proof
listed in the execution brief, then the complete test suite. The opt-in real
proof must fail closed when enabled inputs are missing or invalid and must
exercise a configured production hook through `sbx sync`.
