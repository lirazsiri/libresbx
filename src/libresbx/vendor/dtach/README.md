# Bundled dtach 0.9

LibreSBX distributes the upstream `dtach` 0.9 executable for Linux x86-64 so
an installed distribution can make detachable sessions available without a
network connection.

## Provenance and checksums

- Upstream project: <https://dtach.sourceforge.net/>
- Release archive:
  <https://downloads.sourceforge.net/project/dtach/dtach/0.9/dtach-0.9.tar.gz>
- `dtach-0.9.tar.gz` SHA-256:
  `32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3`
- `dtach` SHA-256:
  `c5812ff1701524451c04a753c160631a60a89b9f6116200e9ad0e4f58fce5ef3`

The unmodified upstream release archive is included beside the executable.
`COPYING` is the corresponding upstream GNU General Public License version 2
text.

The static executable incorporates musl 1.2.5 libc and startup code from the
pinned `musl-dev` package. `MUSL-COPYRIGHT` is the exact musl 1.2.5 copyright
and MIT license notice (SHA-256
`f9bc4423732350eb0b3f7ed7e91d530298476f8fec0c6c427a1c04ade22655af`),
from the upstream `v1.2.5` `COPYRIGHT` file. GCC's static link also supplies
its `crtbeginT.o` and `crtend.o` runtime objects and may select required
routines from `libgcc.a`; `GCC-COPYING.RUNTIME` is the exact GCC 13.2.0
`COPYING.RUNTIME` notice (SHA-256
`9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74`).
The repository's root `LICENSE` supplies the GPLv3 text referenced by that
exception. No other runtime library is linked into the payload.

## Rebuilding

`rebuild.sh --output PATH` runs on Linux x86-64 with Docker or Podman. It uses
the Alpine 3.20.3 image
`docker.io/library/alpine@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a`
pinned to the multi-platform index digest and requests its Linux x86-64
variant. The exact build packages are:

- `gcc=13.2.1_git20240309-r1`
- `musl-dev=1.2.5-r3`
- `binutils=2.42-r1`
- `make=4.4.1-r2`

The script verifies the source archive before building and the output
afterward. The compiler and linker invocation is recorded directly in the
script. It produces a static, stripped ELF executable byte-for-byte identical
to the checked-in payload.

## ARM64 guests

`dtach-aarch64` is built from the same unmodified source for Apple silicon
and Linux ARM64 microVMs. Its SHA-256 is
`da62e3d41efc160e91d1b4f378cb3cd85c2a899517cc4f6a04c2fc8c18508e1b`.
Run `rebuild-aarch64.sh --output PATH` on an ARM64 host with Microsandbox.
The script pins the Alpine ARM64 image and GCC 15.2, musl 1.2.6,
binutils 2.45.1, and make 4.4.1 packages and verifies both checksums.
`MUSL-AARCH64-COPYRIGHT` contains musl 1.2.6's license notice;
`GCC-COPYING.RUNTIME` also applies to this payload. Both payloads remain
static executables that run inside Linux guests, never on the macOS host.

## Source-only packaging

In a disposable checkout or unpacked source distribution, run
`bash distribution/build-guest-tools.sh` before building the wheel. This
requires Zig with Linux musl cross-compilation support, Python 3.10+, make,
tar and shasum. It verifies the included upstream source, builds both static
Linux executables and updates the package's expected digests to match the
local build. It does not need Docker or a guest. This changes files in the
build tree. Do not commit those generated files over the release payloads.
