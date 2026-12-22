#!/usr/bin/env bash
# Run on a NixOS host with KVM. Optionally pass a saved node:22-bookworm archive.
set -euo pipefail
archive=${1:+$(realpath "$1")}
cd "$(dirname "$0")/.."
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
nix_cli=(nix --extra-experimental-features 'nix-command flakes')
"${nix_cli[@]}" profile add --profile "$root/profile" .
runtime=$("${nix_cli[@]}" build --no-link --print-out-paths .#default.microsandbox)
export PATH="$root/profile/bin:$PATH"
msb="$runtime/bin/msb"
export HOME="$root/home" MSB_HOME="$root/msb"
export XDG_CONFIG_HOME="$root/config" XDG_STATE_HOME="$root/state" XDG_CACHE_HOME="$root/cache"
unset SBX_DEFAULT_IMAGE
mkdir "$HOME" "$root/project"

cleanup() {
    cd "$root/project"
    local name
    name=$(sbx ls -q .)
    if [[ -n "$name" ]]; then sbx rm --force "$name"; fi
    cd /
    rm -rf "$root"
}
trap cleanup EXIT

nixos-version
echo "$msb"
version=$("$msb" --version)
echo "$version"
test "$(sbx version)" = "$version"
libresbx diagnose
if [[ -n "$archive" ]]; then "$msb" image load -i "$archive"; fi

cd "$root/project"
git init -q -b main
echo host > message
git add message
git -c user.name="${GIT_AUTHOR_NAME:-Test}" -c user.email="${GIT_AUTHOR_EMAIL:-test@example.invalid}" \
    commit -qm 'Seed test repository'
sbx /bin/sh -ec '
    uname -a
    test "$(cat message)" = host
    echo guest > message
    git -c user.name="$(git log -1 --format=%an)" -c user.email="$(git log -1 --format=%ae)" \
        commit -qam "Change the guest copy"
'
test "$(cat message)" = host
test "$(git show refs/remotes/sbx/main:message)" = guest
box=$(sbx ls -q .)
test -n "$box"
sbx ls --json .
"$msb" inspect "$box" >/dev/null
sbx exec "$box" -- /bin/echo EXEC_OK
status=0
sbx exec "$box" -- /bin/sh -c "exit 17" || status=$?
test "$status" -eq 17
sbx stop "$box"
sbx --name "$box" /bin/sh -ec 'test "$(cat message)" = guest'
sbx rm --force "$box"
remaining=$(sbx ls -q .)
test -z "$remaining"
test "$("$msb" --version)" = "$version"
test "$(sbx version)" = "$version"
echo "NixOS lifecycle passed"
