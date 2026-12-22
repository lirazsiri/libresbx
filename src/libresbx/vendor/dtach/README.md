# Building dtach 0.9 for Linux guests

LibreSBX ships a fallback for guests without dtach. Wheels and release
archives contain static Linux executables for x86-64 and ARM64, including
when built on macOS. Sessions need no network access or compiler.

A clean Git checkout contains [Ned Crigler’s upstream source](https://sourceforge.net/projects/dtach/files/dtach/0.9/)
and the GPL license in COPYING. The tarball matches the SHA-256 published by
[SourceForge](https://sourceforge.net/projects/dtach/files/dtach/0.9/dtach-0.9.tar.gz/download)
and [Homebrew](https://formulae.brew.sh/api/formula/dtach.json).

| File | SHA-256 |
| --- | --- |
| dtach-0.9.tar.gz | `32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3` |
| dtach | `524be51a0dbb24d13d548bf653787d0a54a5d0810bab6112de7d39bef7ee6ad1` |
| dtach-aarch64 | `ff054cde590334a688cbf6fded2c670b4299ab0cda5acc8d25186cfcb1893280` |

## Reproduce the build

In a Python 3.10+ virtual environment at the repository root, run

```sh
python -m pip install --only-binary=:all: --require-hashes -r distribution/build.txt
python distribution/build-guest-tools.py
python -c 'import setuptools.build_meta as b; b.build_wheel("dist")'
```

Zig 0.17.1 supplies the cross-compiler and musl. See ZIG-LICENSE and
MUSL-COPYRIGHT for their license notices. The build uses the same config.h
for both targets. It contains the defines from the upstream configure script
with CC set to `python-zig cc -target <cpu>-linux-musl` and the matching
`--host=<cpu>-linux-musl`. The build fixes the date in the version banner
at the Unix epoch. It never runs a target executable on the build host.

The build writes the two ignored files beside the archive. Packaging checks
both against pins in src/libresbx/dtach_payload.py. Review compiler, source,
configuration, licenses and both hashes together when updating the toolchain.
