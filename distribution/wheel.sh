#!/bin/bash
# Native GitHub runners, Python 3.12. No dependency resolution in release jobs.
set -euo pipefail
python -m venv build/builder
builder="$PWD/build/builder/bin/python"
"$builder" -m pip install --only-binary=:all: --require-hashes -r distribution/build.txt
# Always start a release from the pinned source, even on a reused checkout.
"$builder" distribution/build-guest-tools.py
mkdir -p dist
if [[ $(uname -sm) == 'Linux x86_64' ]]; then
  "$builder" -c 'import setuptools.build_meta as backend; backend.build_sdist("dist")'
fi
"$builder" -c 'import setuptools.build_meta as backend; backend.build_wheel("dist")'
python -m venv build/smoke
smoke="$PWD/build/smoke/bin"
"$smoke/python" -m pip install --only-binary=:all: --require-hashes -r distribution/runtime.txt
"$smoke/python" -m pip install --no-index --no-deps dist/*.whl
"$smoke/python" -m pip check
"$smoke/python" -I -c 'from libresbx.dtach_payload import resolve_dtach_payload; print([resolve_dtach_payload(architecture=cpu) for cpu in ("x86_64", "aarch64")])'
"$smoke/sbx" --help
"$smoke/libresbx" --help
"$smoke/msb" --version
(cd "$RUNNER_TEMP" && "$smoke/sbx" --dry-run /bin/true) > build/smoke-plan
grep -F "$smoke/msb create" build/smoke-plan
