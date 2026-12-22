#!/bin/sh
# Usage: curl -fsSL https://raw.githubusercontent.com/lirazsiri/libresbx/main/install.sh | sh && export PATH="$HOME/.local/bin:$PATH"
# Keep execution inside main so a truncated download cannot start an installation.
set -eu

say() { printf '%s\n' "libresbx: $*"; }
fail() { say "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

as_root() {
    if [ "$(id -u)" = 0 ]; then
        "$@"
    elif has sudo; then
        sudo "$@"
    else
        fail "Installing system dependencies requires root or sudo. Install them and rerun."
    fi
}

install_apple_git() (
    # Ask Apple's updater for CLT, as Homebrew's installer does. Keep the
    # discovery marker only for this operation; never remove another install's.
    marker=/tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress
    if [ ! -e "$marker" ]; then
        as_root touch "$marker"
        trap 'as_root rm -f "$marker"' EXIT
        trap 'exit 130' INT
        trap 'exit 143' TERM
    fi
    say "Installing Apple's Command Line Tools for Git (this may take several minutes)"
    updates=$(softwareupdate --list) || fail "Apple's software catalog is unavailable. Check connectivity and rerun."
    label=$(printf '%s\n' "$updates" | sed -n 's/^[[:space:]]*\*[[:space:]]*Label: \(Command Line Tools.*\)/\1/p' | sort -V | tail -1)
    [ -n "$label" ] || fail "Apple did not offer Command Line Tools. Run xcode-select --install, finish setup, and rerun."
    as_root softwareupdate --install "$label"
    as_root xcode-select --switch /Library/Developer/CommandLineTools
)

system_packages() {
    say "Installing system dependencies: $*"
    if [ "$os" = Darwin ]; then
        if has brew; then
            brew install "$@"
        else
            install_apple_git
        fi
    elif has apt-get; then
        as_root apt-get update
        as_root apt-get install -y --no-install-recommends "$@"
    elif has dnf; then
        as_root dnf install -y "$@"
    elif has zypper; then
        as_root zypper --non-interactive install "$@"
    elif has pacman; then
        as_root pacman -S --needed --noconfirm "$@"
    else
        fail "No supported package manager found. Install $* with your OS package manager, then rerun."
    fi
}

download() {
    curl --fail --show-error --location --proto '=https' --tlsv1.2 \
        --retry 3 "$1" --output "$2" || fail "Download failed: $1. Check connectivity and rerun."
}

compatible_msb() {
    "$1" --version 2>/dev/null | awk '
        $1 == "msb" && $2 ~ /^[0-9]+\.[0-9]+\.[0-9]+$/ {
            split($2, v, ".")
            if (v[1] > 0 || v[2] > 6 || (v[2] == 6 && v[3] >= 8)) ok = 1
        }
        END { exit !ok }
    '
}

main() {
    source_dir=
    case "${1:-}" in
        --help|-h)
            cat <<'HELP'
Install LibreSBX, Python, and Microsandbox for the current user.
Usage: sh install.sh [--source CHECKOUT]

By default, install the latest published stable GitHub release of LibreSBX.
--source installs a local checkout instead (also useful for offline development).
Commands go in ~/.local/bin; the manual goes in ~/.local/share/man/man1.
Existing compatible uv and Microsandbox installations are reused.
Missing Git and download utilities use OS packages, Apple CLT, or Homebrew.
Otherwise uv and Microsandbox use their official upstream installers.
Linux requires glibc >= 2.28 and accessible /dev/kvm; macOS requires Apple silicon.
HELP
            return ;;
        --source)
            [ "$#" = 2 ] || fail "Usage: sh install.sh --source CHECKOUT"
            source_dir=$(cd "$2" && pwd -P) || fail "Cannot open source checkout: $2"
            [ -f "$source_dir/pyproject.toml" ] && [ -f "$source_dir/sbx.1" ] || \
                fail "Source must contain pyproject.toml and sbx.1."
            ;;
        '') [ "$#" = 0 ] || fail "Unexpected empty argument." ;;
        *) fail "Unknown option: $1 (see --help)" ;;
    esac

    os=$(uname -s)
    arch=$(uname -m)
    case "$os" in Linux|Darwin) ;; *) fail "Unsupported operating system: $os. Use macOS or Linux." ;; esac
    case "$arch" in
        x86_64|amd64) arch=amd64 ;;
        arm64|aarch64) arch=arm64 ;;
        *) fail "Unsupported architecture: $arch. Use AMD64 or ARM64." ;;
    esac
    # Rosetta reports x86_64 on an ARM Mac. Run the whole installer natively.
    if [ "$os:$arch" = Darwin:amd64 ]; then
        if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ]; then
            fail "Run this installer in a native Apple silicon terminal (disable Rosetta)."
        fi
        fail "Intel Macs are not supported by Microsandbox. Use Apple silicon macOS or AMD64/ARM64 Linux."
    fi
    say "Detected $os $arch"
    if [ "$os" = Darwin ] && [ "$(sysctl -n kern.hv_support 2>/dev/null || true)" != 1 ]; then
        fail "macOS hardware virtualization is unavailable (kern.hv_support is not 1). Microsandbox cannot start sandboxes here. If this is a macOS VM, use the native Mac host or a Linux VM with nested virtualization."
    fi
    if [ "$os" = Linux ]; then
        if has nixos-version; then
            if [ -n "$source_dir" ]; then
                fail "On NixOS, run nix profile add . from the LibreSBX checkout."
            fi
            fail "On NixOS with flakes, run nix profile add github:lirazsiri/libresbx
For other profiles and declarative installation, see https://github.com/lirazsiri/libresbx/blob/main/docs/nixos.md"
        fi
        glibc=$(getconf GNU_LIBC_VERSION 2>/dev/null || true)
        printf '%s\n' "$glibc" | awk '$1 == "glibc" { split($2,v,"."); if (v[1]>2 || (v[1]==2 && v[2]>=28)) ok=1 } END { exit !ok }' || \
            fail "Microsandbox requires glibc 2.28 or newer. Use a recent glibc-based Linux distribution."
    fi

    : "${HOME:?HOME must be set}"
    bin_dir="$HOME/.local/bin"
    mkdir -p "$bin_dir"
    original_path=$PATH
    PATH="$bin_dir:$PATH"
    export PATH

    # Git is needed at runtime; macOS's /usr/bin/git may only be a CLT stub.
    set --
    if [ "$os" = Darwin ] && [ "$(command -v git || true)" = /usr/bin/git ] && ! xcode-select -p >/dev/null 2>&1; then
        set -- "$@" git
    else
        git --version >/dev/null 2>&1 || set -- "$@" git
    fi
    if [ "$os" = Linux ]; then
        has curl || set -- "$@" curl ca-certificates
        has tar || set -- "$@" tar
        has gzip || set -- "$@" gzip
        has sha256sum || set -- "$@" coreutils
    fi
    [ "$#" = 0 ] || system_packages "$@"
    hash -r
    git --version >/dev/null 2>&1 || fail "Git is still unavailable. Finish your OS developer-tools setup and rerun."
    if ! has curl || ! has tar; then
        fail "curl and tar are required. Install them and rerun."
    fi

    temporary=$(mktemp -d "${TMPDIR:-/tmp}/libresbx-install.XXXXXXXX")
    trap 'rm -rf "$temporary"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    if ! has uv; then
        if has brew; then
            brew install uv
        else
            say "Installing uv from astral.sh"
            download https://astral.sh/uv/install.sh "$temporary/uv-install.sh"
            UV_INSTALL_DIR="$bin_dir" UV_NO_MODIFY_PATH=1 sh "$temporary/uv-install.sh"
        fi
    fi
    hash -r
    has uv || fail "uv installation did not produce a command on PATH."

    # An existing MSB_HOME installation may not yet have its command on PATH.
    msb_home=${MSB_HOME:-"$HOME/.microsandbox"}
    case "$msb_home" in /*) ;; *) msb_home="$(pwd -P)/$msb_home" ;; esac
    if ! has msb && [ -x "$msb_home/bin/msb" ]; then
        ln -s "$msb_home/bin/msb" "$bin_dir/msb"
    fi
    if ! has msb || ! compatible_msb "$(command -v msb)"; then
        say "Installing Microsandbox from install.microsandbox.dev"
        download https://install.microsandbox.dev "$temporary/msb-install.sh"
        sh "$temporary/msb-install.sh"
    fi
    # dash can cache the old executable even after an earlier PATH entry appears.
    hash -r
    if ! has msb || ! compatible_msb "$(command -v msb)"; then
        fail "Microsandbox 0.6.8 or newer is required. Check for an older msb shadowing the new installation in ~/.local/bin."
    fi
    # LibreSBX discovers msb at conventional locations, not arbitrary PATH entries.
    if [ ! -e "$bin_dir/msb" ]; then
        msb_command=$(command -v msb)
        case "$msb_command" in /*) ;; *) msb_command="$(pwd -P)/$msb_command" ;; esac
        ln -s "$msb_command" "$bin_dir/msb"
    fi
    say "Using $(command -v msb) ($(msb --version))"
    msb doctor || fail "Microsandbox is not ready. Fix the checks above, then rerun the installer. Linux needs access to /dev/kvm, including nested virtualization inside a VM."

    if [ -z "$source_dir" ]; then
        say "Finding the latest published stable LibreSBX release"
        release_url=$(curl --fail --show-error --location --proto '=https' --tlsv1.2 \
            --retry 3 --output /dev/null --write-out '%{url_effective}' \
            https://github.com/lirazsiri/libresbx/releases/latest) || \
            fail "No stable release could be found. Check GitHub connectivity and published releases, then rerun."
        case "$release_url" in
            https://github.com/lirazsiri/libresbx/releases/tag/*) release_tag=${release_url##*/} ;;
            *) fail "GitHub did not return a published stable release." ;;
        esac
        printf '%s\n' "$release_tag" | awk '/^v?[0-9]+\.[0-9]+\.[0-9]+$/ { ok=1 } END { exit !ok }' || \
            fail "The latest release must have a stable MAJOR.MINOR.PATCH tag."
        say "Downloading LibreSBX $release_tag"
        download "https://github.com/lirazsiri/libresbx/archive/refs/tags/$release_tag.tar.gz" "$temporary/libresbx.tar.gz"
        mkdir "$temporary/source"
        tar -xzf "$temporary/libresbx.tar.gz" -C "$temporary/source" --strip-components=1
        source_dir="$temporary/source"
    fi
    say "Installing LibreSBX and Python (if needed)"
    # We checked the host msb above. Do not install a different private copy.
    printf '%s\n' microsandbox > "$temporary/host-runtime.txt"
    UV_TOOL_BIN_DIR="$bin_dir" uv tool install --force --excludes "$temporary/host-runtime.txt" --python '>=3.10' "$source_dir"
    # Only this installer owns self-updates. Registry installs also use uv.
    tool_dir=$(uv tool dir)
    : > "$tool_dir/libresbx/.libresbx-standalone"
    mkdir -p "$HOME/.local/share/man/man1"
    install -m 644 "$source_dir/sbx.1" "$HOME/.local/share/man/man1/sbx.1"
    install -m 644 "$source_dir/sbx.1" "$HOME/.local/share/man/man1/libresbx.1"
    # uv handles the user's shell startup files, including fish.
    uv_executable=$(command -v uv)
    if ! PATH="$original_path" SHELL="${SHELL:-/bin/bash}" UV_TOOL_BIN_DIR="$bin_dir" "$uv_executable" tool update-shell; then
        say 'Shell setup needs attention. Add ~/.local/bin to PATH, or use the full command path below.'
    fi
    "$bin_dir/sbx" --help >/dev/null
    say "Installed. Try: $bin_dir/sbx /bin/echo hello"
    say "For this terminal, run: export PATH=\"\$HOME/.local/bin:\$PATH\""
    say "Then sign in to your agent on the host, cd to your project, and run: sbx codex"
}

main "$@"
