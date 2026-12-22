"""Build Ubuntu source packages and send signed uploads to the LibreSBX PPA."""
import argparse
import base64
from email.utils import formatdate
from ftplib import FTP
import sys
from pathlib import Path
import shutil
import subprocess
import tempfile

from channels import archives, fetch
from release import api, gh, require, version_tuple, view

SERIES = {"jammy": "22.04", "noble": "24.04", "resolute": "26.04"}
TEMPLATE = Path(__file__).resolve().with_name("ppa")
KEY = "0C0D26B42BC313A9860F09223550862EB55D27B6"


def build(parent, series, version, revision, hashes, manual, sign):
    number = f"{version}+ppa{revision}~{SERIES[series]}.1"
    root = parent / ("libresbx-" + number)
    shutil.copytree(TEMPLATE, root)
    launcher = root / "sbx"
    launcher.write_text(launcher.read_text().replace("@VERSION@", version)
                        .replace("@AMD64@", hashes["x86_64-unknown-linux-gnu"])
                        .replace("@ARM64@", hashes["aarch64-unknown-linux-gnu"]))
    (root / "sbx.1").write_bytes(manual)
    (root / "debian/changelog").write_text(
        f"libresbx ({number}) {series}; urgency=medium\n\n"
        f"  * Pin both Linux runtimes to the immutable LibreSBX {version} release.\n\n"
        f" -- Liraz Siri <liraz@liraz.org>  {formatdate(localtime=False)}\n"
    )
    options = ["--force-sign", "--sign-backend=gpg", "--sign-keyid=" + KEY] if sign else ["--no-sign"]
    if sys.platform == "darwin":
        # Homebrew supplies the source tools without a Debian package database.
        db = parent / "dpkg"
        db.mkdir()
        (db / "status").touch()
        options.append("--admindir=" + str(db))
    subprocess.run(["dpkg-buildpackage", "-S", "-sa", "-nc", "-d", *options],
                   cwd=root, check=True)
    return parent / f"libresbx_{number}_source.changes"


def upload(changes):
    # Like dput, transfer the signed manifest last. Launchpad verifies the
    # signature and hashes before accepting the upload into this archive.
    subprocess.run(["gpg", "--verify", changes], check=True)
    files = [line.split()[-1] for line in changes.read_text().split("\nFiles:\n")[1]
             .split("\n") if line.startswith(" ")]
    require(files and all(Path(n).name == n for n in files), "Invalid upload filenames")
    with FTP("ppa.launchpad.net", timeout=60) as ftp:
        ftp.login()
        ftp.cwd("~liraz/ubuntu/libresbx/")
        for name in files + [changes.name]:
            with (changes.parent / name).open("rb") as stream:
                ftp.storbinary("STOR " + name, stream)
    print("Submitted", changes.name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("--series", nargs="+", choices=SERIES, default=list(SERIES))
    parser.add_argument("--revision", type=int, default=1)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--unsigned", type=Path, help="Output directory for testing")
    mode.add_argument("--upload", action="store_true", help="Sign locally and submit to Launchpad")
    args = parser.parse_args()
    version_tuple(args.version)
    require(args.revision > 0, "Expected a positive PPA revision")
    tag = "v" + args.version
    gh("release", "verify", tag)
    hashes = archives(view(tag), args.version)
    manual = base64.b64decode(api(f"contents/sbx.1?ref={tag}")["content"])
    require(f"LibreSBX {args.version}".encode() in manual.splitlines()[0], "Unexpected man page")
    submitted = set()
    if args.upload:
        require(sys.stdin.isatty(), "Run make ppa in your terminal to sign the uploads.")
        url = "https://api.launchpad.net/devel/~liraz/+archive/ubuntu/libresbx"
        for status in ("Published", "Pending"):
            rows = fetch(f"{url}?ws.op=getPublishedSources&source_name=libresbx&exact_match=true&status={status}")
            submitted.update(row["source_package_version"] for row in rows["entries"])
    with tempfile.TemporaryDirectory() as tmp:
        for series in args.series:
            if f"{args.version}+ppa{args.revision}~{SERIES[series]}.1" in submitted:
                print("Already submitted", series)
                continue
            path = (args.unsigned or Path(tmp)).resolve() / series
            path.mkdir(parents=True)
            changes = build(path, series, args.version, args.revision, hashes, manual, args.upload)
            if args.upload:
                upload(changes)


if __name__ == "__main__":
    main()
