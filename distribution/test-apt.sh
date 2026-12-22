#!/bin/bash
# Official multi-platform indexes, tested on native AMD64 and ARM64 runners.
set -euo pipefail
images=(
  debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c
  debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
  ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
  ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
  ubuntu:26.04@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd
)
for image in "${images[@]}"; do
  echo "::group::$image"
  docker run --rm -i -v "$1:/repo:ro" "$image" sh -se <<'TEST'
export DEBIAN_FRONTEND=noninteractive
sed 's|^URIs: https://lirazsiri.github.io/libresbx$|URIs: file:/repo|' \
  /repo/libresbx.sources >/etc/apt/sources.list.d/libresbx.sources
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
apt-cache policy libresbx
apt-get -o Acquire::Retries=3 -y --no-install-recommends install libresbx
arch=$(dpkg --print-architecture)
version=$(dpkg-query -W -f='${Version}' libresbx)
test -f "/repo/pool/main/l/libresbx/libresbx_${version}_${arch}.deb"
cd /tmp
sbx --help >/dev/null
libresbx --dry-run /bin/true | grep -F /usr/lib/libresbx/python/bin/msb
apt-get remove -y libresbx
test ! -e /usr/bin/sbx
TEST
  echo '::endgroup::'
done
