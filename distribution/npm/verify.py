"""Test registry packages against the SHA-256 subjects of a verified GitHub release."""

import base64
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile

TARGETS = {
    ("darwin", "arm64"): "darwin-arm64",
    ("linux", "x86_64"): "linux-x64-gnu",
    ("linux", "aarch64"): "linux-arm64-gnu",
}
SCOPE = "@lirazsiri/libresbx-"


def checked_package(name, version, digests):
    filename = f"{name.lstrip('@').replace('/', '-')}-{version}.tgz"
    archive = Path(filename)
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != digests[filename]:
        raise ValueError(f"{filename} differs from the immutable release")
    with tarfile.open(archive) as source:
        package = json.load(source.extractfile("package/package.json"))
    if package["name"] != name or package["version"] != version or package.get("scripts"):
        raise ValueError(f"Unexpected package metadata in {filename}")
    return archive, package, "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def prepare(version, subjects):
    digests = {s["name"]: s["digest"]["sha256"] for s in subjects
               if s.get("name", "").endswith(".tgz")}
    native = SCOPE + TARGETS[sys.platform, platform.machine()]
    dependencies = {SCOPE + target: version for target in TARGETS.values()}
    root = {"name": "verify-cli", "private": True, "dependencies": {"libresbx": version}}
    packages = {"": root}
    local_files = []
    for name in ("libresbx", *dependencies):
        # Fetch without installing. Trust only bytes covered by the release attestation.
        subprocess.run(["npm", "pack", "--ignore-scripts", "--silent", f"{name}@{version}"], check=True)
        archive, manifest, integrity = checked_package(name, version, digests)
        if name == "libresbx" and manifest.get("optionalDependencies") != dependencies:
            raise ValueError("The CLI must pin each platform runtime to this release")
        if manifest.get("dependencies") or manifest.get("peerDependencies"):
            raise ValueError(f"Unexpected additional dependencies in {name}")
        if name != "libresbx" and manifest.get("optionalDependencies"):
            raise ValueError(f"Unexpected optional dependencies in {name}")
        filename = f"{name.split('/')[-1]}-{version}.tgz"
        entry = {k: manifest[k] for k in ("version", "bin", "optionalDependencies", "os", "cpu", "libc")
                 if k in manifest}
        entry.update(resolved=f"https://registry.npmjs.org/{name}/-/{filename}", integrity=integrity)
        if name != "libresbx":
            entry["optional"] = True
        packages["node_modules/" + name] = entry
        if name in ("libresbx", native):
            local_files.append(archive.resolve())
    Path("package.json").write_text(json.dumps(root))
    Path("package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": packages}))
    return local_files


def release_version(predicate):
    tag = predicate["tag"]
    if predicate["repository"] != "lirazsiri/libresbx" or not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", tag):
        raise ValueError("Unexpected release repository or version")
    return tag[1:]


def main():
    statement = json.loads(Path("../release.json").read_text())["verificationResult"]["statement"]
    archives = prepare(release_version(statement["predicate"]), statement["subject"])
    flags = ["--ignore-scripts", "--no-audit", "--no-fund"]
    subprocess.run(["npm", "ci", *flags], check=True)
    subprocess.run(["npm", "audit", "signatures"], check=True)
    subprocess.run(["npx", "--offline", "libresbx", "--help"], check=True)
    # npm ci cannot install globally. Give npm only the two verified local archives.
    prefix = Path("global").resolve()
    subprocess.run(["npm", "install", "--global", "--offline", "--prefix", prefix,
                    *flags, *archives], check=True)
    subprocess.run([prefix / "bin/libresbx", "--help"], check=True)
    for location in (Path("node_modules/.bin"), prefix / "bin"):
        plan = subprocess.check_output([location / "sbx", "--dry-run", "/bin/true"], text=True)
        if "python/bin/msb" not in plan:
            raise SystemExit(f"Missing private runtime in {location}")


if __name__ == "__main__":
    main()
