# Publishing a stable release

From a checkout of the upstream repository with Git, Python 3.10+ and a
signed-in GitHub CLI that supports release verification, run

```sh
make release VERSION=1.2.3
```

This **publishes** the current remote main branch. Review the changes and
complete any required isolated VM test before running it. To provide a
custom explanation, pass `NOTES=/path/to/notes.md`. Otherwise the command
lists the changes since the last release. It never stages your local work.

The command prepares a version commit in a clean worktree and pushes it
to main using maintainer access. It waits for the release commit's tests,
security checks, source rebuild and native packages. It compares the npm
launchers, adds checksums, verifies the uploaded draft against local files,
and publishes an immutable tag. Use the maintainer's GitHub credentials
so the release event starts downstream workflows.

GitHub Actions publishes the wheels and source distribution through PyPI
trusted publishing. The npm workflow verifies the release, publishes the
three runtime packages before the launcher and compares registry integrity.
It uses the npm environment and trusted publisher configured on each package.
Linux jobs exercise the direct DEB and RPM downloads.

The command updates the Homebrew tap and Arch recipe with the verified
archive hashes, then refreshes the verification example and README links
using the PyPI source attestation. It keeps a tap checkout under the Git
directory unless you provide `TAP_DIR`. The command needs push access to
both repositories. The shell installer follows the latest stable release.
Nix reads the project version from source.

## Recovery

Rerun the same command after a transient failure. It resumes an existing
version, checks the release commit, and refuses mismatched draft files or
a downgrade. If a push failed, inspect the worktree path printed in the log.
Check [Actions](https://github.com/lirazsiri/libresbx/actions) for failures.
Retry a failed publisher on its existing run. For manual npm dispatch, use
the published tag as the workflow ref. A published release cannot be edited.
Corrections to published files require a new version.

## Debian and Ubuntu

The default final step, `make apt VERSION=1.2.3`, signs the shared APT
repository using the local release key. Run in a terminal with dpkg and
GnuPG. The command checks the immutable DEBs on both platforms before
indexing them. Only metadata is committed. The Pages workflow fetches
those same verified files, checks APT installation and removal on both
CPUs, and deploys after the checks pass. If deployment fails, retry the
workflow without signing again. Update the embedded key and distribute
the refreshed source file before the signing key expires. When the source
file changes, refresh its SHA-256 and check the key fingerprint in the
[installation guide](../docs/installation.md#debian-and-ubuntu).

## Optional Ubuntu PPA

Use this separate channel only if you want the first-run downloader.
Install dpkg and GnuPG and keep the
registered release key local. Use the GnuPG prompt to authorize signatures.
The command signs source uploads for Ubuntu 22.04, 24.04 and 26.04 and
submits them to [Launchpad](https://launchpad.net/~liraz/+archive/ubuntu/libresbx).
Launchpad builds the AMD64 and ARM64 packages. Check its build results and
acceptance notices separately from the upload status.

To resume just this step run `make ppa VERSION=1.2.3`. Already published
and pending source versions are skipped. For a packaging fix to one series
use `python3 distribution/ubuntu.py 1.2.3 --series noble --revision 2 --upload`.
For a local test use `--unsigned /path/to/new/directory` instead of `--upload`.

The PPA builds a launcher and manual from source. On the first run per
user and version it downloads the matching Linux archive and checks the
SHA-256 pinned in the signed source package. On a host without internet
access use the full DEB from GitHub. No private keys are required in CI.
