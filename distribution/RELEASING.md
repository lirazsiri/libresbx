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
