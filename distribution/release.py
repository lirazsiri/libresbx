"""Publish the tested artifacts for a stable LibreSBX tag with the maintainer's gh login."""
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import zipfile

REPO = "lirazsiri/libresbx"
PLATFORMS = {
    "ubuntu-24.04": ("x86_64-unknown-linux-gnu", "linux-x64-gnu", "amd64"),
    "ubuntu-24.04-arm": ("aarch64-unknown-linux-gnu", "linux-arm64-gnu", "arm64"),
    "macos-15": ("aarch64-apple-darwin", "darwin-arm64", None),
}
CHECKS = {"tests", "packages", "aikido", "osv", "clamav", "codeql", "fuzz", "scorecard"}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def run(*cmd, cwd=None):
    return subprocess.check_output(cmd, text=True, cwd=cwd).strip()


def api(path):
    return json.loads(run("gh", "api", f"repos/{REPO}/{path}"))


def gh(*args):
    return run("gh", *args, "--repo", REPO)


def version_tuple(version):
    require(re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", version),
            "Expected a stable version like 1.2.3")
    return tuple(map(int, version.split(".")))


def wait_for_checks(sha):
    for _ in range(120):
        jobs = api(f"actions/runs?head_sha={sha}&event=push&branch=main&per_page=100")
        checks = {Path(r["path"]).stem: r for r in jobs["workflow_runs"]
                  if r["head_sha"] == sha and r["head_branch"] == "main"}
        for name, check in checks.items():
            if check["status"] == "completed":
                require(check["conclusion"] == "success", f"Check failed: {check['html_url']}")
        pending = CHECKS.difference(checks) | {
            name for name, r in checks.items() if r["status"] != "completed"
        }
        if not pending:
            return checks["packages"]["id"]
        print("Waiting for", sorted(pending), flush=True)
        time.sleep(15)
    raise SystemExit("Timed out waiting for release checks")


def collect(source, dest, version):
    dest.mkdir()
    windows = source / "packages-windows-2025"
    wheel = windows / f"libresbx-{version}-py3-none-win_amd64.whl"
    require(list(windows.iterdir()) == [wheel] and wheel.is_file() and not wheel.is_symlink(),
            "Expected the tested Windows x64 wheel")
    with zipfile.ZipFile(wheel) as package:
        require(package.testzip() is None and
                f"libresbx-{version}.dist-info/WHEEL" in package.namelist(),
                "Invalid Windows wheel")
    shutil.copyfile(wheel, dest / wheel.name)
    cli = f"libresbx-{version}.tgz"
    for runner, (triple, platform, deb) in PLATFORMS.items():
        directory = source / f"packages-{runner}"
        npm = f"lirazsiri-libresbx-{platform}-{version}.tgz"
        names = {cli, npm, f"libresbx-{version}-{triple}.tar.gz"}
        if deb:
            names.update([f"libresbx_{version}_{deb}.deb",
                          f"libresbx-{version}-1.{triple.split('-')[0]}.rpm"])
        require({p.name for p in directory.iterdir()} == names, f"Unexpected artifacts on {runner}")
        for name in names:
            path = directory / name
            require(path.is_file() and not path.is_symlink() and path.stat().st_size,
                    f"Invalid artifact {name}")
            if name.endswith(".tgz"):
                with tarfile.open(path) as package:
                    meta = json.load(package.extractfile("package/package.json"))
                expected = "libresbx" if name == cli else f"@lirazsiri/libresbx-{platform}"
                require(meta["name"] == expected and meta["version"] == version
                        and "scripts" not in meta, f"Incorrect npm manifest in {name}")
                if name == cli:
                    require(meta["optionalDependencies"] == {
                        f"@lirazsiri/libresbx-{p}": version for _, p, _ in PLATFORMS.values()
                    }, "Wrong runtime dependencies")
                    if (dest / name).exists():
                        require(gzip.decompress(path.read_bytes()) ==
                                gzip.decompress((dest / name).read_bytes()),
                                "npm launchers differ between runners")
                        continue
            shutil.copyfile(path, dest / name)


def checksums(directory):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.iterdir())}


def missing_assets(release, directory, sha):
    require(release["targetCommitish"] == sha, "Unexpected release commit")
    expected = checksums(directory)
    for asset in release["assets"]:
        name = asset["name"]
        require(name in expected and asset["state"] == "uploaded"
                and asset["digest"] == "sha256:" + expected[name]
                and asset["size"] == (directory / name).stat().st_size, f"Unexpected asset {name}")
        del expected[name]
    return list(expected)


def view(tag):
    return json.loads(gh("release", "view", tag, "--json",
                         "isDraft,isImmutable,isPrerelease,targetCommitish,assets,tagName"))


def download_packages(build, directory):
    gh("run", "download", str(build), "--dir", directory)
    return directory


def publish(version, sha, download=download_packages):
    tag = "v" + version
    version_tuple(version)
    require(re.fullmatch(r"[a-f0-9]{40}", sha), "Expected a full commit ID")
    require(f'version = "{version}"' in run("git", "show", sha + ":pyproject.toml").splitlines(),
            "Version does not match source")
    require(api("immutable-releases")["enabled"], "Immutable releases must be enabled")
    releases = json.loads(gh("release", "list", "--limit", "100", "--json", "tagName,isDraft"))
    existing = next((r for r in releases if r["tagName"] == tag), None)
    if not existing or existing["isDraft"]:
        require(version_tuple(api("releases/latest")["tag_name"].removeprefix("v"))
                < version_tuple(version), "Refusing to roll back latest")
        build = wait_for_checks(sha)
        with tempfile.TemporaryDirectory() as tmp:
            source, dest = Path(tmp) / "actions", Path(tmp) / "assets"
            print(f"Fetching native packages from run {build}", flush=True)
            source = download(build, source)
            collect(source, dest, version)
            for installer in ("install.sh", "install.ps1"):
                (dest / installer).write_bytes(subprocess.check_output(["git", "show", f"{sha}:{installer}"]))
            sums = checksums(dest)
            (dest / "SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n, h in sums.items()), newline="\n")
            notes = run("git", "show", sha + ":distribution/RELEASE.md")
            require(notes.startswith(f"# LibreSBX {version}\n"), "Wrong release notes")
            if not existing:
                gh("release", "create", tag, "--draft", "--target", sha,
                   "--title", "LibreSBX " + version, "--notes", notes)
            draft = view(tag)
            require(draft["isDraft"] and not draft["isPrerelease"], "Expected a stable draft")
            missing = missing_assets(draft, dest, sha)
            if missing:
                print("Uploading", len(missing), "verified assets", flush=True)
                gh("release", "upload", tag, *(dest / n for n in missing))
            require(not missing_assets(view(tag), dest, sha), "Incomplete draft")
            if not run("git", "ls-remote", "origin", "refs/tags/" + tag):
                if tag not in run("git", "tag", "--list", tag).splitlines():
                    run("git", "tag", "-a", tag, sha, "-m", notes)
                require(run("git", "rev-list", "-1", tag) == sha, "Local tag points elsewhere")
                run("git", "push", "origin", "refs/tags/" + tag)
            require(api("commits/" + tag)["sha"] == sha, "Tag points to another commit")
            print(gh("release", "edit", tag, "--draft=false", "--latest"), flush=True)
    release = view(tag)
    require(release["isImmutable"] and not release["isDraft"] and not release["isPrerelease"]
            and api("commits/" + tag)["sha"] == sha, "Expected immutable release at selected commit")
    for _ in range(12):
        try:
            gh("release", "verify", tag)
            return release
        except subprocess.CalledProcessError:
            time.sleep(10)
    raise SystemExit("Could not verify the signed GitHub release")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("commit", help="Full SHA of the reviewed version commit on main")
    options = parser.parse_args()
    publish(options.version, options.commit)
