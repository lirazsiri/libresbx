#!/bin/sh
set -eu

[ "$#" -eq 2 ] && [ "$1" = --output ] || {
    echo 'usage: rebuild-aarch64.sh --output PATH' >&2
    exit 2
}
output=$2
case "$output" in /*) ;; *) output=$(pwd)/$output ;; esac
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$(dirname -- "$output")"
name=libresbx-dtach-build-$$
cleanup() {
    msb stop "$name" >/dev/null 2>&1 || :
    msb rm "$name" >/dev/null 2>&1 || :
}
trap cleanup EXIT HUP INT TERM
msb run --name "$name" --no-tty \
    --mount-dir "$here:/input:ro" \
    --mount-dir "$(dirname -- "$output"):/output" \
    alpine@sha256:e311ae748be7f56ae5cba304bc488f0786df68ee507513f654a5cc8597cffb42 \
    -- /bin/sh -ec '
        printf "%s  %s\n" \
            32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3 \
            /input/dtach-0.9.tar.gz | sha256sum -c -
        apk add --no-cache gcc=15.2.0-r5 musl-dev=1.2.6-r3 \
            binutils=2.45.1-r1 make=4.4.1-r4
        mkdir /build
        tar -xzf /input/dtach-0.9.tar.gz -C /build
        cd /build/dtach-0.9
        ./configure CFLAGS="-I. -Os -static -fno-ident -std=gnu17 -fno-pie" \
            LDFLAGS="-static -no-pie -Wl,--build-id=none"
        SOURCE_DATE_EPOCH=0 make \
            CFLAGS="-I. -Os -static -fno-ident -std=gnu17 -fno-pie" \
            LDFLAGS="-static -no-pie -Wl,--build-id=none"
        strip -R .comment -R .note.gnu.build-id dtach
        cp dtach "/output/$1"
    ' rebuild "$(basename -- "$output")"
python3 - "$output" <<'VERIFY'
import hashlib
import pathlib
import sys

expected = "da62e3d41efc160e91d1b4f378cb3cd85c2a899517cc4f6a04c2fc8c18508e1b"
if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest() != expected:
    sys.exit("rebuilt dtach-aarch64 checksum mismatch")
VERIFY
chmod 755 "$output"
