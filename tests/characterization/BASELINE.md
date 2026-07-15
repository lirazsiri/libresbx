# Backend-policy foundation baseline

Recorded before the harness was changed, from commit `918aeda`, using Python
3.12 on Ubuntu. These commands intentionally document the old suite topology;
the harness tests now assert that normal runs import `bwrapwrap` from this
checkout's absolute `src/` directory.

## Full legacy suite

```console
$ env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/ -q -ra
67 passed, 4 skipped
```

The four explicit skips belonged to the now-deleted
`tests/test_fork.py`, a discarded Claude experiment:

```console
$ env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_fork.py -q -ra
1 passed, 4 skipped
```

This is baseline evidence only. The experiment's behavior is intentionally
excluded from the retained comparison surface.

## Fixed retained-legacy inventory

The retained comparison inventory is exactly:

- `tests/test_cli.py`
- `tests/test_dry_run.py`
- `tests/test_integration.py`
- `tests/test_userbinds.py`

```console
$ env PATH=/usr/bin:/bin PYTHONPATH="$PWD/src" python3 -m pytest tests/test_cli.py tests/test_dry_run.py tests/test_integration.py tests/test_userbinds.py -q -ra
66 passed
```

The deterministic autouse fixture now supplies HOME, Cargo, Rustup, Claude, and
PATH state. Consequently, legacy conditional returns are never driven by the
developer's actual HOME or installed commands; newly owned tests are checked by
AST and may not silently return at all.
