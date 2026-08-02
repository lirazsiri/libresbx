#!/bin/sh
set -eu

usage() {
    echo "usage: rebuild.sh --output PATH" >&2
    exit 2
}

[ "$#" -eq 2 ] && [ "$1" = "--output" ] || usage
output=$2
case "$output" in
    /*) ;;
    *) output=$(pwd)/$output ;;
esac

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
source_archive=$here/dtach-0.9.tar.gz
source_sha256=32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3
binary_sha256=c5812ff1701524451c04a753c160631a60a89b9f6116200e9ad0e4f58fce5ef3
image=docker.io/library/alpine@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a

printf '%s  %s\n' "$source_sha256" "$source_archive" | sha256sum -c -
mkdir -p "$(dirname -- "$output")"

runner=${CONTAINER_RUNTIME:-}
if [ -z "$runner" ]; then
    if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
        runner=docker
    elif command -v podman >/dev/null 2>&1; then
        runner=podman
    else
        echo "rebuild requires a working Docker or Podman runtime" >&2
        exit 1
    fi
fi

"$runner" run --rm --platform linux/amd64 \
    -v "$here:/input:ro" \
    -v "$(dirname -- "$output"):/output" \
    "$image" /bin/sh -euxc '
        apk add --no-cache \
            gcc=13.2.1_git20240309-r1 \
            musl-dev=1.2.5-r3 \
            binutils=2.42-r1 \
            make=4.4.1-r2
        mkdir /build
        tar -xzf /input/dtach-0.9.tar.gz -C /build
        cd /build/dtach-0.9
        ./configure CC=gcc \
            CFLAGS="-I. -Os -static -fno-ident" \
            LDFLAGS="-static -Wl,--build-id=none"
        SOURCE_DATE_EPOCH=0 make CC=gcc \
            CFLAGS="-I. -Os -static -fno-ident" \
            LDFLAGS="-static -Wl,--build-id=none"
        strip -R .comment -R .note.gnu.build-id dtach
        cp dtach "/output/$1"
    ' rebuild "$(basename -- "$output")"

chmod 755 "$output"
printf '%s  %s\n' "$binary_sha256" "$output" | sha256sum -c -
