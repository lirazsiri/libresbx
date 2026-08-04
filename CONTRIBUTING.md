# Contributing

## Synchronization-hook fixtures

Changes to `sbx sync` or `sync-hook` handling should keep the examples in
`tests/fixtures/sync_hooks` executable and covered by focused tests. The shell
and Python fixtures are standalone authoring references. The
`examples/sync-hooks/genie_db_sync.py` example is the complete Genie database
hook used in practice; keep it independent of LibreSBX imports and cover its
reconciliation behavior with focused tests.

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

Bootstrap the repository-owned test environment explicitly after cloning or
when Python or `pyproject.toml`, `setup.py`, or `requirements-test.txt`
changes. Ordinary test runs never install or update dependencies:

```bash
make test-bootstrap
make test
```

From the repository root, run focused and complete checks independently:

```bash
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/test_docs.py tests/test_packaging.py \
  tests/unit/test_synchronization.py tests/unit/test_microsandbox_backend.py
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q
PYTHONPATH="$PWD/src" .venv/bin/python -m compileall -q src tests
git diff --check
```

The real proof is opt-in and fail-closed. Supply an absolute executable,
private state home, and resolvable image, then run both provider and production
paths:

```bash
export LIBRESBX_REAL_MSB_SYNC_HOOKS=1
export LIBRESBX_TEST_MSB=/absolute/path/to/msb
export LIBRESBX_TEST_MSB_HOME=/absolute/path/to/private-msb-home
export LIBRESBX_TEST_MSB_IMAGE=registry/image@sha256:digest
PYTHONPATH="$PWD/src" .venv/bin/python -m pytest -q \
  tests/test_real_microsandbox_sync_hooks.py \
  -k 'provider_contract or production_hook_end_to_end'
```

Missing, empty, or invalid enabled inputs must fail rather than skip. The
production case must exercise a configured hook through `sbx sync`.
