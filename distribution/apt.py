"""Sign APT metadata on the maintainer machine. Only CI stages the public site."""
import argparse
from email.utils import formatdate
import gzip
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from maintain import update
from release import REPO, api, gh, require, run, version_tuple, view
from ubuntu import KEY

URL = "https://lirazsiri.github.io/libresbx"
ARCHES = ("amd64", "arm64")
POOL = Path("pool/main/l/libresbx")
DIST = Path("dists/stable")


def index(site, packages, version, key):
    public = run("gpg", "--armor", "--export", key)
    require(public.startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----"), "Signing key not found")
    site.mkdir(parents=True, exist_ok=True)
    armored = "\n".join(" " + (line or ".") for line in public.splitlines())
    (site / "libresbx.sources").write_text(
        f"Types: deb\nURIs: {URL}\nSuites: stable\nComponents: main\nSigned-By:\n{armored}\n"
    )
    release = (
        f"Origin: LibreSBX\nLabel: LibreSBX\nSuite: stable\nCodename: stable\n"
        f"Date: {formatdate(usegmt=True)}\nArchitectures: {' '.join(ARCHES)}\n"
        "Components: main\nAcquire-By-Hash: yes\nSHA256:\n"
    )
    for arch in ARCHES:
        name = f"libresbx_{version}_{arch}.deb"
        entries = run("dpkg-scanpackages", "--hash", "sha256", "--arch", arch,
                      "pool", "/dev/null", cwd=packages)
        require(entries.count("Package: ") == 1 and "Package: libresbx" in entries.splitlines()
                and f"Version: {version}" in entries.splitlines()
                and f"Architecture: {arch}" in entries.splitlines()
                and f"Filename: {POOL / name}" in entries.splitlines(), "Unexpected package index")
        path = Path(f"main/binary-{arch}/Packages")
        raw = (entries + "\n\n").encode()
        for relative, data in [(path, raw), (path.with_suffix(".gz"), gzip.compress(raw, mtime=0))]:
            target = site / DIST / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            release += f" {hashlib.sha256(data).hexdigest()} {len(data)} {relative}\n"
    signed = subprocess.check_output(
        ["gpg", "--local-user", key, "--digest-algo", "SHA256", "--clearsign", "--output", "-"],
        input=release.encode())
    subprocess.run(["gpg", "--verify", "-"], input=signed, check=True)
    (site / DIST / "InRelease").write_bytes(signed)


def download(dest, version):
    tag = "v" + version
    gh("release", "verify", tag)
    require(view(tag)["isImmutable"], "Expected an immutable release")
    directory = dest / POOL
    directory.mkdir(parents=True)
    gh("release", "download", tag, "--pattern", f"libresbx_{version}_*.deb", "--dir", directory)
    for arch in ARCHES:
        gh("release", "verify-asset", tag, directory / f"libresbx_{version}_{arch}.deb")


def stage(site, key):
    # APT fetches content-addressed indexes to avoid stale CDN copies during upgrades.
    for file in (site / DIST).glob("main/binary-*/Packages*"):
        target = file.parent / "by-hash/SHA256" / hashlib.sha256(file.read_bytes()).hexdigest()
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target)
    public = (site / "libresbx.sources").read_text().split("Signed-By:\n")[1]
    armor = "\n".join("" if line == " ." else line[1:] for line in public.splitlines()) + "\n"
    info = subprocess.check_output(["gpg", "--show-keys", "--with-colons"], input=armor.encode())
    require(info.decode().split("fpr:::::::::")[1].split(":")[0] == key, "Wrong repository key")
    (site / "libresbx.asc").write_text(armor)
    (site / "index.html").write_text(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>LibreSBX for Debian and Ubuntu</title>
<style>body{{max-width:50em;margin:10vh auto;padding:0 1em;font:18px/1.6 system-ui}}
pre{{overflow:auto;padding:1em;background:#eff3f6}}a{{color:#064c8f}}</style>
<h1>LibreSBX for Debian and Ubuntu</h1>
<p>For AMD64 and ARM64 hosts with KVM. Use Debian 12 or 13 or Ubuntu 22.04, 24.04 or 26.04.</p>
<p>Review the <a href="libresbx.sources">APT source</a> and compare the
<a href="libresbx.asc">signing key</a> fingerprint with the
<a href="https://github.com/{REPO}/blob/main/docs/installation.md">installation guide</a>.</p>
<pre>{key}</pre>
<pre>curl -fsSL {URL}/libresbx.sources -o libresbx.sources
sudo install -m 644 libresbx.sources /etc/apt/sources.list.d/
sudo apt update
sudo apt install libresbx
sbx doctor</pre>
<p>Updates arrive through APT. To remove the package and repository, run</p>
<pre>sudo apt remove libresbx
sudo rm /etc/apt/sources.list.d/libresbx.sources
sudo apt update</pre></html>""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--publish", metavar="VERSION")
    mode.add_argument("--stage", type=Path, help="Assemble and verify the Pages site in CI")
    args = parser.parse_args()
    if args.stage:
        site = args.stage.resolve()
        source = Path("distribution/apt")
        if source.exists():
            shutil.copytree(source, site)
            metadata = (site / DIST / "main/binary-amd64/Packages").read_text()
            version = re.search("^Version: (.*)$", metadata, re.M)[1]
            version_tuple(version)
            download(site, version)
            stage(site, KEY)
        else:
            # Exercise the entire installer before the first maintainer signature.
            require(os.environ.get("GITHUB_ACTIONS") == "true", "CI test only")
            version = api("releases/latest")["tag_name"].removeprefix("v")
            download(site, version)
            with tempfile.TemporaryDirectory() as keys:
                os.environ["GNUPGHOME"] = keys
                run("gpg", "--batch", "--passphrase", "", "--quick-generate-key",
                    "Disposable repository test <ci@example.invalid>", "rsa3072", "sign", "1d")
                key = run("gpg", "--with-colons", "--list-keys").split("fpr:::::::::")[1].split(":")[0]
                index(site, site, version, key)
                stage(site, key)
        return

    version = args.publish
    version_tuple(version)
    require(api("releases/latest")["tag_name"] == "v" + version, "Only publish the latest release")
    require(sys.stdin.isatty(), "Run make apt in your terminal to approve signing.")
    for kind in ("AUTHOR", "COMMITTER"):
        os.environ[f"GIT_{kind}_NAME"] = "Liraz Siri"
        os.environ[f"GIT_{kind}_EMAIL"] = "liraz@liraz.org"

    def sign(root):
        site = root / "distribution/apt"
        existing = site / DIST / "main/binary-amd64/Packages"
        if existing.exists() and f"Version: {version}" in existing.read_text().splitlines():
            print("APT version already signed", version)
            return
        with tempfile.TemporaryDirectory() as tmp:
            download(Path(tmp), version)
            index(site, Path(tmp), version, KEY)
        run("git", "add", "--", "distribution/apt", cwd=root)

    update(Path.cwd(), REPO, f"Sign the shared Debian and Ubuntu repository for LibreSBX {version}",
           "Index both verified release DEBs without repackaging them. Scope the public signing "
           "key to this repository and test both architectures before the Pages deployment.", sign)


if __name__ == "__main__":
    main()
