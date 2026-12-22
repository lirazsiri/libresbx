#!/bin/bash
# Source package maintainers: run in a disposable, unpacked source tree.
# Rebuild both Linux guest helpers without Docker, a VM, or prebuilt dtach.
set -euo pipefail
root=$(pwd -P)
vendor="$root/src/libresbx/vendor/dtach"
archive="$vendor/dtach-0.9.tar.gz"
printf '%s  %s\n' 32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3 "$archive" | shasum -a 256 --check
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for cpu in x86_64 aarch64; do
  mkdir "$tmp/$cpu"
  (
    cd "$tmp/$cpu"
    tar -xzf "$archive" --strip-components=1
    # The upstream version banner expands build-clock macros rejected by
    # Zig's reproducible build mode. Use the same epoch as the native builds.
    sed 's/__DATE__/"Jan  1 1970"/g; s/__TIME__/"00:00:00"/g' main.c > main.fixed
    mv main.fixed main.c
    # Autoconf probes must not run target programs on the build host.
    CC="zig cc -target $cpu-linux-musl" CFLAGS="-Os -static -fno-pie" \
      LDFLAGS="-static -no-pie -s" ./configure --build="$(uname -m)-unknown-$(uname -s)" --host="$cpu-linux-musl"
    make
  )
done
# Bind the package to the exact locally built helpers, retaining runtime
# checksum and static ELF validation even when compiler versions differ.
python3 - "$tmp" <<'PY'
from pathlib import Path
import hashlib
import re
import shutil
import sys

module = Path("src/libresbx/dtach_payload.py")
text = module.read_text()
for cpu, target, constant in (
    ("x86_64", "dtach", "DTACH_SHA256"),
    ("aarch64", "dtach-aarch64", "DTACH_AARCH64_SHA256"),
):
    output = Path(sys.argv[1]) / cpu / "dtach"
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    text, changed = re.subn(rf'(?m)^{constant} = "[a-f0-9]{{64}}"$', f'{constant} = "{digest}"', text)
    if changed != 1:
        sys.exit(f"Missing digest declaration for {target}")
    shutil.copy2(output, module.parent / "vendor/dtach" / target)
module.write_text(text)
PY
PYTHONPATH=src python3 -B -c 'from libresbx.dtach_payload import resolve_dtach_payload as resolve; print(resolve(architecture="aarch64"), resolve(architecture="x86_64"))'
