# Installation

Choose the installer for [macOS or Linux](#macos-and-linux) or
[Windows](#windows-x64), or use a [package manager](#package-managers).
On NixOS, use [Nix](#nixos).

## macOS and Linux

- **macOS 14+** requires Apple silicon and hardware virtualization.
  Open a native terminal with Rosetta disabled.
- **Linux** requires AMD64 or ARM64, glibc 2.28+ and read/write access to
  `/dev/kvm`. Inside a VM, enable nested virtualization on the host.

Run the [shell installer](../install.sh) from your usual account.

```sh
curl -fsSL https://liraz.org/libresbx.sh | sh
```

The installer sets up the latest stable release of LibreSBX and installs
Python, Git and Microsandbox as needed. It may ask for your password to
install system packages.

Open a new terminal and run [`sbx doctor`](#verify-the-installation).
To use the current terminal, [update your PATH](#troubleshooting) first.

## Windows x64

Open a regular 64-bit PowerShell window and run the
[PowerShell installer](../install.ps1).

```powershell
irm https://liraz.org/libresbx.ps1 | iex
```

The installer checks the download against the checksum published with the
latest GitHub release. It sets up LibreSBX, Python, Git and Microsandbox
for your account.

**Windows Hypervisor Platform is required to run sandboxes.**

- If it’s off, the installer asks for administrator approval to enable it.
- If it’s already on but the hypervisor isn’t running, the installer may
  ask for approval to start it at boot.
- If prompted, restart Windows, then run `sbx doctor` in regular PowerShell.

Once the checks pass, [try your first sandbox](#verify-the-installation).
To remove LibreSBX, run `uv tool uninstall libresbx`.

## Package managers

Choose [npm](#npm-and-other-nodejs-clients), [pip](#pip), [Homebrew](#homebrew),
[uv or pipx](#uv-and-pipx), [Nix](#nixos) or [APT](#debian-and-ubuntu).
After installation, [check your setup](#verify-the-installation).

### npm and other Node.js clients

On macOS or Linux, use Node.js 22.15+ on the 22.x line or Node.js 24+.
Leave optional dependencies enabled to install Python and Microsandbox.
For Git projects, install Git too. The npm package is
[`libresbx`](https://www.npmjs.com/package/libresbx). The name `sbx` belongs
to another project.

| Client | Install | Try once |
| --- | --- | --- |
| npm | `npm install -g libresbx` | `npx libresbx doctor` |
| pnpm | `pnpm add -g libresbx` | `pnpm dlx libresbx doctor` |
| Bun | `bun add -g libresbx` | `bunx libresbx doctor` |
| Yarn | | `yarn dlx libresbx doctor` |
| mise | `mise use -g npm:libresbx` | |

### pip

In a Python 3.10+ virtual environment, run

```sh
pip install libresbx
```

The [PyPI package](https://pypi.org/project/libresbx/) includes Microsandbox.
Install Git separately to work with Git projects.

### Homebrew

```sh
brew install lirazsiri/tap/libresbx
```

The [LibreSBX formula](https://github.com/lirazsiri/homebrew-tap) includes
Python and Microsandbox. Remove it with `brew uninstall lirazsiri/tap/libresbx`.

### uv and pipx

To use `sbx` across projects without activating a virtual environment, run

```sh
uv tool install libresbx
```

With pipx, run `pipx install libresbx`. To try LibreSBX without installing
it permanently, run `uvx libresbx doctor`.

### NixOS

With flakes enabled, install LibreSBX for your account.

```sh
nix profile add github:lirazsiri/libresbx
```

See [LibreSBX on NixOS](nixos.md) for other profiles and declarative setup.

### Debian and Ubuntu

Use the [LibreSBX APT repository](https://lirazsiri.github.io/libresbx/)
to get updates through APT. It supports AMD64 and ARM64 on Debian 12 and 13
and Ubuntu 22.04, 24.04 and 26.04. The package includes Python and Microsandbox.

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

For a standalone DEB, see [Prebuilt downloads](#prebuilt-downloads).

To remove the package and repository, run

```sh
sudo apt remove libresbx
sudo rm /etc/apt/sources.list.d/libresbx.sources
sudo apt update
```

## Verify the installation

Check that your system can run sandboxes.

```sh
sbx doctor
```

Once the checks pass, run a command in a sandbox from your project directory.

```sh
sbx /bin/echo hello
```

The first run downloads the image and may take a few minutes. When you see
`hello`, you’re ready to [run a coding agent](../README.md#quick-start).

## Prebuilt downloads

Choose the [release](https://github.com/lirazsiri/libresbx/releases/latest)
matching your host. The portable archives include Python, Microsandbox and
the manual. Extract one into an empty directory and run `bin/sbx doctor`.
Keep the directory intact and add its `bin` directory to PATH. Install Git
for Git workflows. To upgrade, replace the entire directory.

| Platform | Portable archive suffix | System package |
| --- | --- | --- |
| Apple silicon, macOS 14+ | `aarch64-apple-darwin.tar.gz` | |
| Linux x86-64 | `x86_64-unknown-linux-gnu.tar.gz` | amd64 DEB or x86_64 RPM |
| Linux ARM64 | `aarch64-unknown-linux-gnu.tar.gz` | arm64 DEB or aarch64 RPM |

Before installing a downloaded file, check its SHA-256 against `SHA256SUMS`.
You can verify a file directly against GitHub's signed release record with a
recent GitHub CLI. For example, for the x86-64 Linux archive run

```sh
gh release verify-asset v1.2.2 libresbx-1.2.2-x86_64-unknown-linux-gnu.tar.gz -R lirazsiri/libresbx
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

## Updates

Use the same tool you used to install LibreSBX.

| Installed with | Update command |
| --- | --- |
| Shell or PowerShell installer | `sbx update` |
| npm | `npm install -g libresbx@latest` |
| pip | `pip install --upgrade libresbx` in the same Python environment |
| Homebrew | `brew upgrade lirazsiri/tap/libresbx` |
| uv | `uv tool upgrade libresbx` |
| pipx | `pipx upgrade libresbx` |
| Nix profile | `nix profile upgrade libresbx` |
| APT repository | `sudo apt update` then `sudo apt upgrade` |

If you installed Microsandbox separately, update it with `msb update`.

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
On Windows, add `-NoModifyPath` to change PATH only in the current shell.

Allow extra time and disk space for the first build. See the
[source and build instructions](../src/libresbx/vendor/dtach/README.md)
for build requirements.
