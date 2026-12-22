# Installation

The one-command installer in the README detects the operating system and CPU,
installs missing dependencies, and installs the latest published stable GitHub
release. Ordinary pushes, unpublished tags, drafts, and prereleases are not updates.
It does not require a preinstalled Python, pip, pipx, uv, or Microsandbox.
A `curl | sh` invocation requires curl; if you transfer `install.sh` to a minimal
Linux machine and run `sh install.sh`, it installs curl too.

## Install from PyPI

On a supported host with Python 3.10 or newer, [PyPI](https://pypi.org/project/libresbx/)
provides the `sbx` and `libresbx` commands and their Python dependencies. Install
Git for work in Git repositories. LibreSBX also needs the native Microsandbox
runtime, including the `msb` command and its firmware library.

Reuse a working Microsandbox 0.6.8 or newer, or follow the
[Microsandbox CLI installation guide](https://github.com/superradcompany/microsandbox/blob/main/docs/cli/overview.mdx#install)
for macOS or Linux. The upstream installer puts `msb` in a location where
LibreSBX can find it. If you installed `msb` in a custom location, link it from
`~/.local/bin/msb`.

```sh
export PATH="$HOME/.local/bin:$PATH"
msb --version
msb doctor
python3 -m venv "$HOME/.venvs/libresbx"
. "$HOME/.venvs/libresbx/bin/activate"
python -m pip install libresbx
sbx /bin/echo hello
```

Use `python -m pip install --upgrade libresbx` in the same environment to update.

### Install both packages from PyPI

If you need Microsandbox too, its upstream 0.7.13 wheels include `msb` and its
firmware for Apple silicon macOS 14+ and glibc 2.28+ Linux on AMD64 or ARM64.
Create and activate the virtual environment as above, then install both
packages and put the virtual environment's `msb` launcher where LibreSBX looks
for it. Use this option when `~/.local/bin/msb` is free. Keep the virtual
environment in place while you use the link.

```sh
python -m pip install libresbx 'microsandbox==0.7.13'
mkdir -p "$HOME/.local/bin"
ln -s "$VIRTUAL_ENV/bin/msb" "$HOME/.local/bin/msb"
msb doctor
sbx /bin/echo hello
```

## Supported hosts

- Apple silicon macOS. Microsandbox does not support Intel Macs. Run from a
  native terminal on Apple silicon, rather than a Rosetta terminal. Hardware
  virtualization must be available (`sysctl -n kern.hv_support` returns `1`).
  A macOS VM without this capability can install software but cannot run
  Microsandbox sandboxes; use the native Mac host for sandbox launches.
- AMD64 or ARM64 Linux with glibc 2.28 or newer and read/write access to
  `/dev/kvm`. Alpine/musl hosts are unsupported by the upstream runtime.

The installer checks macOS virtualization support before downloading dependencies
and runs `msb doctor` before installing LibreSBX. If KVM is missing,
enable hardware virtualization in firmware, or nested virtualization on the
outer host when installing in a VM. If access is denied, ask your administrator
to grant your account access to `/dev/kvm` (commonly through the `kvm` group),
then sign in again. The installer cannot enable hardware features on an outer host.

## What gets installed

Compatible existing tools are reused. Missing Git and download utilities come
from apt, dnf, zypper, pacman, or an existing Homebrew installation. Installing
system packages may request sudo. On a Mac without Git or Homebrew, the installer asks Apple's Software Update
service to install Command Line Tools. This can take several minutes and request
your administrator password. If Apple does not offer the package, it explains
how to finish setup with `xcode-select --install` and rerun.

The installer uses [uv](https://docs.astral.sh/uv/) to install LibreSBX in its
own Python environment, downloading Python when needed. Missing uv comes from
Homebrew when available, otherwise Astral's official installer. Missing or
outdated Microsandbox comes from its
[official installer](https://github.com/superradcompany/microsandbox/blob/main/scripts/install.sh),
which selects the platform bundle and checks its published SHA-256 checksum.
No additional package repositories or Homebrew taps are added.

Commands go in `~/.local/bin`, manuals in `~/.local/share/man/man1`, and
Microsandbox normally in `~/.microsandbox` (or your existing `MSB_HOME`).
The installer asks uv to configure future shells. The README's installation line
also updates PATH in your current sh/bash/zsh terminal, so `sbx` works immediately.
If you ran `sh install.sh` directly, activate it in your current terminal with:

```sh
export PATH="$HOME/.local/bin:$PATH"
sbx /bin/echo hello
```

For fish, use `fish_add_path ~/.local/bin`. If your shell cannot be detected or
its configuration cannot be updated, the installer prints a notice; commands
are still available by their full paths. If `man sbx` does not find the manual,
add `~/.local/share/man` to your manual search path.

Linux host-file clipboard paste additionally uses `wl-clipboard` on Wayland or
`xclip` on X11. These are optional and are not needed to launch sandboxes.

## Updates and local checkouts

Run `sbx update` to check GitHub immediately and install a newer stable release.
If your version is already current or newer, it leaves the installation alone.
It uses the selected release's installer and the existing uv installation.
It reuses a compatible Microsandbox installation; manage runtime updates
separately with `msb update`. Rerunning the curl installation line also installs
the latest stable release.

Interactive commands check for updates at most once every 24 hours. When a newer
release is available, LibreSBX asks `Install now? [y/N]`. Answering no (or pressing
Enter) continues your command and suppresses prompts for 24 hours from your answer.
Answering yes installs the release and resumes your original command with the
updated CLI. A failed accepted update reports the error instead of starting the
workload. Manual `sbx update` bypasses the daily delay.

Noninteractive runs, CI, help, version, diagnostics, dry runs, and configuration
saves do not check for updates. Automatic network failures are quiet and retry
after an hour; explicit updates report failures. Set `LIBRESBX_NO_UPDATE_CHECK=1`
to disable automatic checks. Check timing is stored in
`$XDG_STATE_HOME/libresbx/update.json` (normally
`~/.local/state/libresbx/update.json`). Concurrent invocations share the same
check and prompt lock.

Only the shell installer enables self-updates. For package-managed installs,
use the original package manager, including `uv tool upgrade libresbx` when
you installed directly with uv. Use Git for editable checkouts.
The public release flow requires a public repository and at least one published
stable release containing `install.sh`; it does not request GitHub credentials.

For a local checkout, including an unpublished development version:

```sh
sh install.sh --source .
```

This uses the same dependency setup and installs the checkout and its matching
manual. It can work offline when all dependencies and Python build requirements
are already available in uv's cache (`UV_OFFLINE=1`).

## Verify a clean Linux install

Use the host's existing Microsandbox to create a minimal Ubuntu VM. The guest
must expose `/dev/kvm` to test sandbox launches as well as installation, so the
host must support nested virtualization. On an ARM64 Mac, this tests Linux ARM64.

From a committed checkout containing `install.sh`, create the disposable VM and
copy the source archive into it:

```sh
test_vm="libresbx-install-$(date +%s)"
source_archive=$(mktemp /tmp/libresbx-source.XXXXXX)
git archive --format=tar.gz -o "$source_archive" HEAD
msb create --name "$test_vm" --nested-virt --memory 3G ubuntu:26.04
msb copy "$source_archive" "$test_vm":/tmp/source.tar.gz
```

Check that the guest has none of the required tools, then run the installer
through a pipe. `--source` selects the committed checkout; all dependency
downloads and installation are real.

```sh
msb exec "$test_vm" -- sh -c '
set -eu
uname -sm
ls -l /dev/kvm
for tool in curl git python3 uv msb; do
    if command -v "$tool"; then
        echo "Unexpected preinstalled tool: $tool" >&2
        exit 1
    fi
done
mkdir /tmp/libresbx-source
tar -xzf /tmp/source.tar.gz -C /tmp/libresbx-source
cat /tmp/libresbx-source/install.sh |
    sh -s -- --source /tmp/libresbx-source
'
```

Prove that the installed command can create, inspect, execute in, stop, restart,
and remove a nested sandbox. Also check that a workload's exit status survives:

```sh
msb exec "$test_vm" -- sh -c '
set -eu
export PATH="$HOME/.local/bin:$PATH"
mkdir /tmp/sbx-smoke
cd /tmp/sbx-smoke
printf "FROM ubuntu:26.04\n" > /tmp/smoke-template
sbx --no-docker -t /tmp/smoke-template /bin/echo FIRST_RUN_OK
box=$(sbx ls -q .)
sbx ls --json .
msb inspect "$box"
sbx exec "$box" -- /bin/echo EXEC_OK
if sbx exec "$box" -- /bin/sh -c "exit 17"; then
    echo "Expected workload failure" >&2
    exit 1
else
    test "$?" -eq 17
fi
sbx stop "$box"
sbx --name "$box" /bin/echo RESTART_OK
sbx rm --force "$box"
test -z "$(sbx ls -q .)"
'
```

Clean up the outer VM and archive, including after a failed test:

```sh
msb stop "$test_vm"
msb rm "$test_vm"
rm "$source_archive"
```

This tests a fresh Linux installation. A temporary home or second user on an
existing Mac still inherits system-wide developer tools, so it does not replace
verification on a clean macOS installation.
