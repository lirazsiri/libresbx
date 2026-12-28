# Installation

The [shell installer](../README.md#install) installs missing host tools,
including Python, Git and Microsandbox. It tracks published stable releases.

On NixOS, use `nix profile add github:lirazsiri/libresbx` or the
[declarative NixOS module](nixos.md#install-declaratively).

## Windows x64

Open regular 64-bit PowerShell in a local NTFS checkout of LibreSBX and run
the [PowerShell installer](../install.ps1).

```powershell
.\install.ps1 -Source .
```

This installs [uv](https://docs.astral.sh/uv/) if missing. uv provides
Python 3.12 if needed and installs LibreSBX with its pinned native
Microsandbox runtime. Both `sbx` and `libresbx` become available in the
current shell and on your user PATH. Pass `-NoModifyPath` to limit the
PATH change to this shell. Rerun the same command to update from source.

Once the installer is on GitHub and a Windows wheel is published to PyPI,
you can install the latest stable version without a checkout.

```powershell
irm https://raw.githubusercontent.com/lirazsiri/libresbx/main/install.ps1 | iex
```

Use `sbx update` to update a published install and
`uv tool uninstall libresbx` to remove it.

If `doctor` reports an inactive hypervisor, ask an administrator to enable
**Windows Hypervisor Platform** under **Turn Windows features on or off**
and restart Windows. This is a one-time machine setup step. Run `sbx doctor`
again in regular PowerShell. Preview and Git discovery work without the
hypervisor. Local sandboxes require it.

Once the check passes, change to your project directory and run
`sbx codex`. The first run downloads the image. Subsequent runs reuse
the sandbox. Keep both LibreSBX and Microsandbox unelevated.

LibreSBX searches absolute PATH entries, Git for Windows registry entries,
the usual system and per-user installation directories, and the Git bundled
with the Codex primary runtime. If Git is missing, the installer adds a
private copy of MinGit under `%LOCALAPPDATA%\LibreSBX\MinGit`. This leaves
your system Git configuration alone.

The CLI uses USERPROFILE when HOME is unset. Keep state in a private
directory. A bind such as `C:\work\data` appears at `/mnt/c/work/data`.
For a persistent terminal, run `sbx -d . /bin/bash`, then press Ctrl-P
followed by Ctrl-Q to detach. Run `sbx sessions` to find the session
number. For example, `sbx attach :1` reconnects to session 1 in the
current sandbox. For image and file paste, let the terminal send Ctrl-V
through to the application.

## Homebrew

```sh
brew install lirazsiri/tap/libresbx
```

This installs the [project’s own formula](https://github.com/lirazsiri/homebrew-tap)
with its private Python and Microsandbox runtime. The fully qualified command
[trusts only that formula](https://docs.brew.sh/Tap-Trust).
Upgrade with `brew upgrade lirazsiri/tap/libresbx` and remove with
`brew uninstall lirazsiri/tap/libresbx`.

## npm and other Node.js clients

Use Node.js 22.15+ on the 22.x line or Node.js 24+. Leave optional
dependencies enabled. [libresbx](https://www.npmjs.com/package/libresbx)
includes both commands and selects the matching runtime from
`@lirazsiri` without an install script. The npm package named `sbx`
belongs to another project.

| Client | Install | Try once |
| --- | --- | --- |
| npm | `npm install -g libresbx` | `npx libresbx doctor` |
| pnpm | `pnpm add -g libresbx` | `pnpm dlx libresbx doctor` |
| Bun | `bun add -g libresbx` | `bunx libresbx doctor` |
| Yarn | | `yarn dlx libresbx doctor` |
| mise | `mise use -g npm:libresbx` | |

Upgrade with `npm install -g libresbx@latest` or the equivalent in your client.

## Install from PyPI

In a Python 3.10+ virtual environment, run

```sh
pip install libresbx
```

For an isolated command, use `uv tool install libresbx` or `pipx install libresbx`.
Try `uvx libresbx doctor` without a persistent install.

Starting with 1.1, CPython installations include the
[Microsandbox runtime and firmware](https://pypi.org/project/microsandbox/).
Install Git for Git projects. LibreSBX 1.0 requires a separate Microsandbox
installation (0.6.8 or newer).

## Debian and Ubuntu

The [LibreSBX APT repository](https://lirazsiri.github.io/libresbx/) serves
the same package per architecture (AMD64 or ARM64) on Debian 12 and 13
and Ubuntu 22.04, 24.04 and 26.04. It includes Python and Microsandbox.
Running a sandbox requires read/write access to `/dev/kvm`.

Run this once to download and verify the repository configuration, add it
to APT and install LibreSBX.

```sh
curl -fsSL https://lirazsiri.github.io/libresbx/libresbx.sources -o libresbx.sources &&
echo '48bf45b0f6d3a9e2926834cea715f8c80fda59741916cffecd154c700321d1d1  libresbx.sources' | sha256sum -c - &&
sudo install -m 644 libresbx.sources /etc/apt/sources.list.d/ &&
sudo apt update &&
sudo apt install libresbx
```

The embedded signing key applies only to this repository. Its fingerprint is
`0C0D 26B4 2BC3 13A9 860F 0922 3550 862E B55D 27B6`.

Run `sbx doctor` to check your host. Future releases arrive through
`sudo apt update` and `sudo apt upgrade`. For a standalone DEB, see
[Prebuilt downloads](#prebuilt-downloads).

To remove the package and repository, run

```sh
sudo apt remove libresbx
sudo rm /etc/apt/sources.list.d/libresbx.sources
sudo apt update
```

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

Before installing a downloaded file, check its SHA-256 against `SHA256SUMS`.
You can verify a file directly against GitHub's signed release record with a
recent GitHub CLI. For example, for the x86-64 Linux archive run

```sh
gh release verify-asset v1.1.2 libresbx-1.1.2-x86_64-unknown-linux-gnu.tar.gz -R lirazsiri/libresbx
```

In a directory containing just the matching download, use
`sudo apt install ./libresbx_*.deb` on Debian or Ubuntu, or
`sudo dnf install ./libresbx-*.rpm` on Fedora. These local packages
do not add repositories. Install a newer file the same way to upgrade.
Remove with `sudo apt remove libresbx` or `sudo dnf remove libresbx`.

## Arch Linux

Review the [PKGBUILD](../contrib/arch/PKGBUILD), then run `makepkg -si` in
`contrib/arch` as a regular user. It installs `libresbx-bin` from the same
verified release archives. Remove it with `sudo pacman -R libresbx-bin`.

## Supported hosts

- **Windows x64** with Windows Hypervisor Platform.
- **macOS 14+** on Apple silicon with hardware virtualization.
- **Linux** on AMD64 or ARM64 with glibc 2.28+ and read/write access to `/dev/kvm`.
  Inside a VM, enable nested virtualization.

## Try it

Run `sbx doctor` to check your system, then `sbx /bin/echo hello` to check that you can start a sandbox.

## Updates

- **Shell and PowerShell installers** — Run `sbx update` for the latest stable release.
- **PyPI** — Run `pip install --upgrade libresbx` in the same Python environment.
- **uv or pipx** — Run `uv tool upgrade libresbx` or `pipx upgrade libresbx`.
- **Standalone Microsandbox** — Run `msb update` if installed separately.

Set `LIBRESBX_NO_UPDATE_CHECK=1` to turn off update prompts.

## Troubleshooting

- **Shell can’t find `sbx` after running the installer?** Run
  `export PATH="$HOME/.local/bin:$PATH"`. In fish, use `fish_add_path ~/.local/bin`.
  For Python tools, try `uv tool update-shell` or `pipx ensurepath` and open a new shell.
- **Sandbox won’t start?** Run `sbx doctor`. On Linux, if access to `/dev/kvm`
  is denied, ask your administrator for access and sign in again.
- **Can’t paste files on Linux?** Install `wl-clipboard` for Wayland or `xclip` for X11.
- **Can’t find the manual?** Add `~/.local/share/man` to your manual search path.

## Install a local checkout

Run `sh install.sh --source .` on Linux or macOS, or `.\install.ps1 -Source .`
on Windows, from the repository root to try unreleased changes.

Building from a Git checkout compiles both Linux guest helpers with the
pinned Zig compiler in the isolated Python build environment. Allow extra
time and disk space for the first build. PyPI wheels and portable packages
already contain both helpers. They work offline without Zig at runtime.
See the [source and build instructions](../src/libresbx/vendor/dtach/README.md).
