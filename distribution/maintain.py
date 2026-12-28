"""Start a stable release and refresh its package channels from the signed release."""
from datetime import date
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.error import HTTPError

from channels import archives, formula, recipes, replace, sdist
from release import REPO, api, publish, require, run, version_tuple


def prepare(root, version, notes):
    project = root / "pyproject.toml"
    old = current_version(project.read_text())
    require(version_tuple(old) < version_tuple(version), "New version must increase")
    project.write_text(replace(project.read_text(), r'^version = "[^"]+"$', f'version = "{version}"'))
    man = root / "sbx.1"
    man.write_text(replace(man.read_text(), r'^\.TH LIBRESBX 1 "[^"]+" "LibreSBX [^"]+"',
                           f'.TH LIBRESBX 1 "{date.today()}" "LibreSBX {version}"'))
    url = f"https://github.com/{REPO}"
    (root / "distribution/RELEASE.md").write_text(
        f"# LibreSBX {version}\n\n{notes.strip()}\n\n"
        f"[Changes since {old}]({url}/compare/v{old}...v{version}) · "
        f"[Installation and verification]({url}/blob/v{version}/docs/installation.md)\n"
    )


def current_version(text):
    return re.search(r'^version = "([^"]+)"$', text, re.M)[1]


def update(repo, slug, subject, body, change):
    """Use a clean branch, never switch the caller's checkout or force a push."""
    def git(*args, cwd=repo):
        return run("git", *args, cwd=cwd)

    remote = git("remote", "get-url", "origin").removesuffix(".git")
    require(remote in {f"https://github.com/{slug}", f"git@github.com:{slug}"}, "Wrong origin")
    git("status", "--short")
    git("diff", "--cached", "--stat")
    git("worktree", "list", "--porcelain")
    git("fetch", "--no-tags", "origin", "main")
    root = Path(tempfile.mkdtemp(prefix="libresbx-release-")).resolve()
    branch = "release/" + root.name
    git("worktree", "add", "-b", branch, root, "origin/main")
    require(f"worktree {root.as_posix()}\n" in git("worktree", "list", "--porcelain")
            and git("branch", "--show-current", cwd=root) == branch, "Unexpected worktree")
    print("Preparing", subject, "in", root, flush=True)
    change(root)
    git("diff", "--check", cwd=root)
    changed = git("status", "--porcelain", cwd=root)
    if changed:
        git("commit", "-am", subject, "-m", body, cwd=root)
        git("push", "origin", "HEAD:refs/heads/main", cwd=root)
    tip = git("rev-parse", "HEAD", cwd=root)
    git("merge-base", "--is-ancestor", tip, "origin/main")
    require(not git("status", "--porcelain", cwd=root), f"Preserving dirty worktree {root}")
    if changed:
        archive = f"archive/{date.today()}/{branch}"
        git("tag", "-a", archive, tip, "-m", subject)
        require(git("rev-parse", archive + "^{}") == tip, "Unexpected archive target")
    git("worktree", "remove", root)
    git("branch", "-d", branch)
    return tip


def start(version):
    run("git", "fetch", "--no-tags", "origin", "main")
    head = run("git", "rev-parse", "origin/main")
    old = current_version(run("git", "show", head + ":pyproject.toml"))
    require(version_tuple(version) >= version_tuple(old), "Refusing to publish an older version")
    if old == version:
        # A retry must use the original version commit, even if main has advanced.
        return run("git", "log", "-1", "--format=%H", "-S", f'version = "{version}"',
                   head, "--", "pyproject.toml")
    require(api("releases/latest")["tag_name"] == "v" + old, "Finish the previous release first")
    notes = os.environ.get("NOTES")
    if notes:
        notes = Path(notes).read_text()
    else:
        run("git", "fetch", "--no-tags", "origin", "tag", "v" + old)
        notes = run("git", "log", "--no-merges", "--format=- %s", f"v{old}..{head}",
                    "--", "src", "pyproject.toml", "install.sh") or "Packaging and documentation updates."

    def bump(root):
        require(run("git", "rev-parse", "HEAD", cwd=root) == head, "main changed, please retry")
        prepare(root, version, notes)

    return update(Path.cwd(), REPO, f"Prepare LibreSBX {version}",
                  "Synchronize the package version, manual and release notes for native builds. "
                  "The publication gate verifies the push checks on this exact commit.", bump)


def tap_repo():
    if os.environ.get("TAP_DIR"):
        return Path(os.environ["TAP_DIR"]).resolve()
    path = Path(run("git", "rev-parse", "--git-common-dir")).resolve() / "release-tap"
    if not path.exists():
        run("gh", "repo", "clone", "lirazsiri/homebrew-tap", path)
    return path


def refresh(version, release):
    hashes = archives(release, version)
    update(tap_repo(), "lirazsiri/homebrew-tap", f"Update LibreSBX to {version}",
           "Use the three verified release archives and their SHA-256 digests. "
           "The tap workflow tests installation, runtime selection and removal on each host.",
           lambda root: formula(root, version, hashes))
    for _ in range(90):
        try:
            sha = sdist(version)
            if sha is not None:
                break
        except HTTPError as err:
            if err.code != 404:
                raise
        time.sleep(10)
    else:
        raise SystemExit("PyPI publication is still missing. Check publish.yml before retrying.")
    update(Path.cwd(), REPO, f"Refresh distribution links and Arch checksums for {version}",
           "Point the provenance and scanner links at the attested PyPI source. "
           "Pin both Arch downloads and the verification example to the immutable release.",
           lambda root: recipes(root, version, hashes, sha))


def main(version):
    version_tuple(version)
    for kind in ("AUTHOR", "COMMITTER"):
        os.environ[f"GIT_{kind}_NAME"] = "Liraz Siri"
        os.environ[f"GIT_{kind}_EMAIL"] = "liraz@liraz.org"
    require(api("immutable-releases")["enabled"], "Enable immutable releases first")
    sha = start(version)
    result = publish(version, sha)
    refresh(version, result)


if __name__ == "__main__":
    require(len(sys.argv) == 2, "Usage: make release VERSION=X.Y.Z")
    main(sys.argv[1])
