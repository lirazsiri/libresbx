#!/bin/bash
# Package the exact tested portable archive. No install scripts or system pip.
set -euo pipefail
version=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')
arch=$(uname -m)
case $arch in
  x86_64) debarch=amd64 ;;
  aarch64) debarch=arm64 ;;
  *) exit 1 ;;
esac
root="$PWD/build/linux-root"
mkdir -p "$root"/usr/{lib/libresbx,bin,share/man/man1}
tar -xzf "artifacts/libresbx-$version-$arch-unknown-linux-gnu.tar.gz" -C "$root/usr/lib/libresbx"
for command in sbx libresbx; do
  ln -s "../lib/libresbx/bin/$command" "$root/usr/bin/$command"
  ln -s "../../../lib/libresbx/share/man/man1/$command.1" "$root/usr/share/man/man1/$command.1"
done
mkdir -p "$root/DEBIAN"
cat > "$root/DEBIAN/control" <<CONTROL
Package: libresbx
Version: $version
Section: utils
Priority: optional
Architecture: $debarch
Maintainer: Liraz Siri <liraz@liraz.org>
Homepage: https://github.com/lirazsiri/libresbx
Depends: libc6 (>= 2.28), git, ca-certificates
Description: Run coding agents in hardware-isolated microVMs
 Includes Python and Microsandbox. Requires read/write access to /dev/kvm.
CONTROL
dpkg-deb --root-owner-group -Zxz -z3 --build "$root" "artifacts/libresbx_${version}_${debarch}.deb"
dpkg-deb -x artifacts/*.deb build/deb-smoke
build/deb-smoke/usr/bin/sbx --help >/dev/null
test -f build/deb-smoke/usr/share/man/man1/libresbx.1
mkdir -p "$PWD/build/rpmbuild"
rpmbuild -bb --define "_topdir $PWD/build/rpmbuild" --define "payload $root/usr" \
  --define "app_version $version" distribution/libresbx.spec
cp build/rpmbuild/RPMS/*/*.rpm artifacts/
rpm -qp --info artifacts/*.rpm
mkdir build/rpm-smoke
rpm2cpio artifacts/*.rpm | (cd build/rpm-smoke && cpio -idm)
build/rpm-smoke/usr/bin/libresbx --help >/dev/null
