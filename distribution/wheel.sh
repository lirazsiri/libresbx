#!/bin/bash
# Native GitHub runners, Python 3.12. No dependency resolution in release jobs.
set -euo pipefail
bin=bin
if [[ $(uname -s) == MINGW* ]]; then
  bin=Scripts
fi
python -m venv build/builder
builder="$PWD/build/builder/$bin/python"
"$builder" -m pip install --only-binary=:all: --require-hashes -r distribution/build.txt
# Always start a release from the pinned source, even on a reused checkout.
"$builder" distribution/build-guest-tools.py
mkdir -p dist
if [[ $(uname -sm) == 'Linux x86_64' ]]; then
  "$builder" -c 'import setuptools.build_meta as backend; backend.build_sdist("dist")'
fi
"$builder" -c 'import setuptools.build_meta as backend; backend.build_wheel("dist")'
python -m venv build/smoke
smoke="$PWD/build/smoke/$bin"
"$smoke/python" -m pip install --only-binary=:all: --require-hashes -r distribution/runtime.txt
"$smoke/python" -m pip install --force-reinstall --no-index --no-deps dist/*.whl
"$smoke/python" -m pip check
"$smoke/sbx" --help
"$smoke/libresbx" --help
"$smoke/msb" --version
"$smoke/python" -I -c 'from libresbx.dtach_payload import resolve_dtach_payload; print([resolve_dtach_payload(architecture=cpu) for cpu in ("x86_64", "aarch64")])'
if [[ $bin == Scripts ]]; then
  test -f dist/*-py3-none-win_amd64.whl
  (cd "$RUNNER_TEMP" && MSYS2_ARG_CONV_EXCL='*' "$smoke/sbx" --dry-run . /bin/true) > build/smoke-plan
  grep -F 'microsandbox\_bundled\bin\msb.exe' build/smoke-plan
  exit 0
fi
(cd "$RUNNER_TEMP" && "$smoke/sbx" --dry-run /bin/true) > build/smoke-plan
grep -F "$smoke/msb create" build/smoke-plan
