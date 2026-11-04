# Installation

The one-command installer in the README detects the operating system and CPU,
installs missing dependencies, and installs the current LibreSBX `main` branch.
It does not require a preinstalled Python, pip, pipx, uv, or Microsandbox.
A `curl | sh` invocation requires curl; if you transfer `install.sh` to a minimal
Linux machine and run `sh install.sh`, it installs curl too.

## Supported hosts

- Apple silicon macOS. Microsandbox does not support Intel Macs. Run from a
  native terminal on Apple silicon, rather than a Rosetta terminal.
- AMD64 or ARM64 Linux with glibc 2.28 or newer and read/write access to
  `/dev/kvm`. Alpine/musl hosts are unsupported by the upstream runtime.

The installer runs `msb doctor` before installing LibreSBX. If KVM is missing,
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
The installer asks uv to configure your shell's PATH. Open a new terminal,
or for the current sh/bash/zsh terminal run:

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

Rerun the one-command installer to update LibreSBX. It reuses a compatible
Microsandbox installation; manage runtime updates separately with `msb update`.
For a local checkout, including an unpublished development version:

```sh
sh install.sh --source .
```

This uses the same dependency setup and installs the checkout and its matching
manual. It can work offline when all dependencies and Python build requirements
are already available in uv's cache (`UV_OFFLINE=1`).
