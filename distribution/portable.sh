#!/bin/bash
# Run on the three native release runners after wheel.sh.
set -euo pipefail
case $(uname -sm) in
  "Darwin arm64")
    target=aarch64-apple-darwin
    digest=048c169011966390a1532ff083434b22a8e2fbbf8d70d8a315f4ed1b65152ba2 ;;
  "Linux x86_64")
    target=x86_64-unknown-linux-gnu
    digest=eff872bb6a82e410bc3299ebde0ab017db93baace8635215644c27ed1a9c5cdf ;;
  "Linux aarch64")
    target=aarch64-unknown-linux-gnu
    digest=a998c6e1aa5032e26f6789e86b39bb51ffd1ea1421b0fc07bd01b0797e9fe6a7 ;;
  *) exit 1 ;;
esac

version=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')
out="$PWD/build/portable"
mkdir -p "$out/bin" "$out/share/man/man1" "$out/licenses" artifacts
fetch() {
  curl --fail --location --retry 3 --proto '=https' -o "$1" "$2"
  printf '%s  %s\n' "$3" "$1" | shasum -a 256 --check
}

# The full archive carries the third-party notices for embedded libraries.
fetch build/python.tar.zst \
  "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-$target-pgo%2Blto-full.tar.zst" "$digest"
zstd -dc build/python.tar.zst | tar -xf - -C build python/licenses
# Use Astral's smaller runtime for distribution. Keep the matching licenses
# from the full build, which the install-only archive omits.
case $target in
  aarch64-apple-darwin) runtime=608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255 ;;
  aarch64-unknown-linux-gnu) runtime=377068f63325422b75679c9c1b3f9a73d5630ea545b289cfe4bc6b969dfd1c20 ;;
  x86_64-unknown-linux-gnu) runtime=482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad ;;
esac
fetch build/runtime.tar.gz \
  "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-$target-install_only_stripped.tar.gz" "$runtime"
tar -xzf build/runtime.tar.gz -C "$out"
cp -R build/python/licenses/. "$out/licenses/"
fetch "$out/licenses/microsandbox.txt" \
  https://raw.githubusercontent.com/superradcompany/microsandbox/v0.7.16/LICENSE \
  a276ca3381fefb9cde42fccae847856085c76027557d62eee83f057eb6c53433
cp LICENSE "$out/"
cp sbx.1 "$out/share/man/man1/"
ln -s sbx.1 "$out/share/man/man1/libresbx.1"
install -m755 distribution/bin/sbx "$out/bin/sbx"
ln -s sbx "$out/bin/libresbx"
# npm excludes symlinks. Keep a real interpreter at the launcher path.
rm "$out/python/bin/python3"
mv "$out/python/bin/python3.12" "$out/python/bin/python3"
ln -s python3 "$out/python/bin/python3.12"
rm -f "$out"/python/bin/{pip*,idle*,2to3*,pydoc*,python*-config}
site="$out/python/lib/python3.12/site-packages"
rm -rf "$site" "$out/python/lib/python3.12/ensurepip" "$out/python/include"
mkdir "$site"
build/smoke/bin/python -c 'import site; print(site.getsitepackages()[0])' >build/site
src=$(cat build/site)
for pkg in libresbx json5 packaging microsandbox psutil; do
  if [[ $pkg == psutil && $(uname) != Darwin ]]; then continue; fi
  cp -R "$src/$pkg" "$src/$pkg"-*.dist-info "$site/"
done
rm -f "$site"/*-*.dist-info/direct_url.json
install -m755 distribution/bin/msb "$out/python/bin/msb"
find "$out" -type d -name __pycache__ -prune -exec rm -rf '{}' +
tar -czf "artifacts/libresbx-$version-$target.tar.gz" -C "$out" bin python share LICENSE licenses

# Verify a relocated copy, including the native SDK, without virtualization.
test_root="$RUNNER_TEMP/portable test"
mkdir "$test_root"
tar -xzf "artifacts/libresbx-$version-$target.tar.gz" -C "$test_root"
cd "$test_root"
export HOME="$PWD/home"
mkdir "$HOME"
bin/sbx --help >/dev/null
bin/libresbx ls --json
python/bin/msb --version
bin/sbx --dry-run /bin/true | grep -F 'python/bin/msb'
python/bin/python3 -I -c 'from libresbx.dtach_payload import resolve_dtach_payload; print(resolve_dtach_payload())'
