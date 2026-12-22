# Installation

Use the [one-command installer](../README.md#install) if you need Python 3.10+
or [Microsandbox 0.6.8+](https://github.com/superradcompany/microsandbox/blob/main/docs/cli/overview.mdx#install).

On NixOS, use `nix profile add github:lirazsiri/libresbx` or the
[declarative NixOS module](nixos.md#install-declaratively).

## Install from PyPI

```sh
pip install libresbx
```

## Supported hosts

- **macOS** on Apple silicon with hardware virtualization.
- **Linux** on AMD64 or ARM64 with glibc 2.28+ and read/write access to `/dev/kvm`.
  Inside a VM, enable nested virtualization.

## Try it

Run `sbx /bin/echo hello` to check that you can start a sandbox.

## Updates

- **One-command installer** — Run `sbx update` for the latest stable release.
- **PyPI** — Run `pip install --upgrade libresbx` in the same Python environment.
- **Microsandbox** — Run `msb update`.

Set `LIBRESBX_NO_UPDATE_CHECK=1` to turn off update prompts.

## Troubleshooting

- **Shell can’t find `sbx` after running the installer?** Run
  `export PATH="$HOME/.local/bin:$PATH"`. In fish, use `fish_add_path ~/.local/bin`.
- **Sandbox won’t start?** Run `msb doctor`. On Linux, if access to `/dev/kvm`
  is denied, ask your administrator for access and sign in again.
- **Can’t paste files on Linux?** Install `wl-clipboard` for Wayland or `xclip` for X11.
- **Can’t find the manual?** Add `~/.local/share/man` to your manual search path.

## Install a local checkout

Run `sh install.sh --source .` from the repository root to try unreleased changes.
