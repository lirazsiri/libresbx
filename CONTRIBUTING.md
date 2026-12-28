# Contributing

Use [GitHub Issues](https://github.com/lirazsiri/libresbx/issues) for bugs,
questions and feature requests. For a bug, include the command, what happened,
what you expected and the versions of LibreSBX and your host OS. Remove
credentials and private paths from examples. Report suspected vulnerabilities
[privately](SECURITY.md).

## First contributions

These small tasks need no running sandbox. Pick one and use the
[test instructions](#running-tests) below.

- Add a valid and an invalid hook name to the [sync hook guide](docs/sync-hooks.md).
  Check both against the name rules in [config.py](src/libresbx/config.py)
  and explain why one fails.
- Add a case for a hook name starting with a hyphen to the configuration
  tests in [test_config.py](tests/unit/test_config.py). Put the directive
  on the second line and check that the error identifies the file, line 2
  and the invalid name.

## Sending changes

Open a pull request against `main`. Describe the problem and how you tested
the change. Keep unrelated changes separate. Add an automated test for new
functionality and a regression test for bug fixes. For changes to how a sandbox
starts or resumes, also exercise the command in a disposable VM.

Outside contributions need a review and a passing Python 3.12 test run.
Resolve review comments and address new warnings before merging. The
[test instructions](#running-tests) below cover local setup.

## Reviewing a pull request

Read the diff against `main` and compare it with the reported problem. Check
that the change stays focused, handles failures and keeps the documentation
accurate. If guest data reaches the host, check that the guest cannot read
credentials or modify host files beyond the access the user granted.

Inspect the tests and the reported results. For a bug fix, check that the
regression test fails before the fix and passes afterward. For a change to
sandbox startup or reuse, look for the disposable VM results.

Use GitHub’s pull request review to point out the affected lines, describe
the impact and request changes for blocking issues. Recheck the updated diff
and test results before approving. Approve when the change solves the
problem, the checks above are satisfied and review concerns are resolved.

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

## Running tests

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

## Verify a clean Linux install

Use the host's existing Microsandbox to create a minimal Ubuntu VM. The guest
must expose `/dev/kvm` to test sandbox launches as well as installation, so the
host must support nested virtualization. On an ARM64 Mac, this tests Linux ARM64.

From a committed checkout containing `install.sh`, create the disposable VM and
copy the source archive into it:

```sh
test_vm="libresbx-install-$(date +%s)"
source_archive=$(mktemp /tmp/libresbx-source.XXXXXX)
git archive --format=tar.gz -o "$source_archive" HEAD
msb create --name "$test_vm" --nested-virt --memory 3G ubuntu:26.04
msb copy "$source_archive" "$test_vm":/tmp/source.tar.gz
```

Check that the guest has none of the required tools, then run the installer
through a pipe. `--source` selects the committed checkout; all dependency
downloads and installation are real.

```sh
msb exec "$test_vm" -- sh -c '
set -eu
uname -sm
ls -l /dev/kvm
for tool in curl git python3 uv msb; do
    if command -v "$tool"; then
        echo "Unexpected preinstalled tool: $tool" >&2
        exit 1
    fi
done
mkdir /tmp/libresbx-source
tar -xzf /tmp/source.tar.gz -C /tmp/libresbx-source
cat /tmp/libresbx-source/install.sh |
    sh -s -- --source /tmp/libresbx-source
'
```

Prove that the installed command can create, inspect, execute in, stop, restart,
and remove a nested sandbox. Also check that a workload's exit status survives:

```sh
msb exec "$test_vm" -- sh -c '
set -eu
export PATH="$HOME/.local/bin:$PATH"
mkdir /tmp/sbx-smoke
cd /tmp/sbx-smoke
printf "FROM ubuntu:26.04\n" > /tmp/smoke-template
sbx --no-docker -t /tmp/smoke-template /bin/echo FIRST_RUN_OK
box=$(sbx ls -q .)
sbx ls --json .
msb inspect "$box"
sbx exec "$box" -- /bin/echo EXEC_OK
if sbx exec "$box" -- /bin/sh -c "exit 17"; then
    echo "Expected workload failure" >&2
    exit 1
else
    test "$?" -eq 17
fi
sbx stop "$box"
sbx --name "$box" /bin/echo RESTART_OK
sbx rm --force "$box"
test -z "$(sbx ls -q .)"
'
```

Clean up the outer VM and archive, including after a failed test:

```sh
msb stop "$test_vm"
msb rm "$test_vm"
rm "$source_archive"
```

This tests a fresh Linux installation. A temporary home or second user on an
existing Mac still inherits system-wide developer tools, so it does not replace
verification on a clean macOS installation.

## Python releases

The [release workflow](.github/workflows/publish.yml) builds the source
archive and tests native wheels on Linux x86-64, Linux ARM64, Apple
silicon and Windows x64. Windows and macOS each publish as soon as their
own checks pass. The Linux job publishes both Linux wheels and the source
archive. Retry only the failed job if a runner is unavailable.

Keep the wheel hashes in `distribution/build.txt` and `distribution/runtime.txt`
up to date when changing those dependencies.

Before publishing, check that the PyPI trusted publisher for `libresbx` matches
the repository `lirazsiri/libresbx`, workflow `publish.yml` and GitHub
environment `pypi`. Only the upload jobs may request a publishing token.
