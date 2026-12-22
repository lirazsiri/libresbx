# Installation

## Shell installer

```sh
curl -fsSL https://raw.githubusercontent.com/lirazsiri/libresbx/v1.1.0/install.sh | sh && export PATH="$HOME/.local/bin:$PATH"
```

The shell installer detects the operating system and CPU,
installs missing dependencies, and installs the latest published stable GitHub
release. Ordinary pushes, unpublished tags, drafts, and prereleases are not updates.
It does not require a preinstalled Python, pip, pipx, uv, or Microsandbox.
A `curl | sh` invocation requires curl; if you transfer `install.sh` to a minimal
Linux machine and run `sh install.sh`, it installs curl too.

## Install from PyPI

Choose one of these commands for LibreSBX 1.1 or later. Use a current uv
or pipx, or run pip inside a Python 3.10+ virtual environment.

| Install | Upgrade | Remove |
| --- | --- | --- |
| `uv tool install libresbx` | `uv tool upgrade libresbx` | `uv tool uninstall libresbx` |
| `pipx install libresbx` | `pipx upgrade libresbx` | `pipx uninstall libresbx` |
| `python -m pip install libresbx` | `python -m pip install -U libresbx` | `python -m pip uninstall libresbx` |

Try `uvx libresbx doctor` without a persistent install. After installation,
run `sbx doctor` and then `sbx /bin/echo hello`. If the shell cannot find sbx,
use `uv tool update-shell` or `pipx ensurepath` and open a new terminal.

Both `sbx` and `libresbx` are installed. On Apple silicon macOS 14+ and
glibc 2.28+ Linux AMD64/ARM64, the CPython environment includes the
[Microsandbox runtime](https://pypi.org/project/microsandbox/0.7.13/)
and firmware. Git is needed for Git projects. Use the shell installer for automatic host prerequisites or on older Apple
silicon Macs with a compatible host runtime. LibreSBX 1.0 requires a
separate Microsandbox installation (0.6.8 or newer).
The runtime also accepts an existing complete Microsandbox home.

## Prebuilt downloads

Choose the [release](https://github.com/lirazsiri/libresbx/releases/latest)
matching your host. The portable archives include Python, Microsandbox and
the manual. Extract one into an empty directory and run `bin/sbx doctor`.
Keep the directory intact and add its `bin` directory to PATH. Install Git
for Git workflows. To upgrade, replace the entire directory.

| Platform | Portable archive suffix | System package |
| --- | --- | --- |
| Apple silicon, macOS 14+ | `aarch64-apple-darwin.tar.gz` | — |
| Linux x86-64 | `x86_64-unknown-linux-gnu.tar.gz` | amd64 DEB or x86_64 RPM |
| Linux ARM64 | `aarch64-unknown-linux-gnu.tar.gz` | arm64 DEB or aarch64 RPM |

Check the archive or package against the release SHA256SUMS before installing.
In a directory containing just the matching download, use
`sudo apt install ./libresbx_*.deb` on Debian or Ubuntu, or
`sudo dnf install ./libresbx-*.rpm` on Fedora. These local packages
do not add repositories. Install a newer file the same way to upgrade.
Remove with `sudo apt remove libresbx` or `sudo dnf remove libresbx`.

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
The installer asks uv to configure future shells. The installation line above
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
