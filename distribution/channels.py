"""Refresh package recipes using the published GitHub and PyPI digests."""
import base64
import json
from pathlib import Path
import re
import urllib.request

from release import PLATFORMS, REPO, require, version_tuple


def digest(value):
    require(re.fullmatch("[0-9a-f]{64}", value), "Expected a SHA-256 digest")
    return value


def fetch(url):
    with urllib.request.urlopen(url, timeout=40) as response:
        return json.load(response)


def sdist(version):
    """Return the attested source digest, or None while platforms are uploading."""
    data = fetch(f"https://pypi.org/pypi/libresbx/{version}/json")
    name = f"libresbx-{version}.tar.gz"
    platforms = {"manylinux_2_28_x86_64", "manylinux_2_28_aarch64", "macosx_14_0_arm64"}
    if version_tuple(version) >= (1, 2, 0):
        platforms.add("win_amd64")
    expected = {f"libresbx-{version}-py3-none-{platform}.whl" for platform in platforms}
    expected.add(name)
    uploaded = {f["filename"] for f in data["urls"]}
    require(data["info"]["version"] == version and len(data["urls"]) == len(uploaded)
            and uploaded <= expected,
            "Unexpected PyPI release files")
    if uploaded != expected:
        return None
    [source] = [f for f in data["urls"] if f["packagetype"] == "sdist"]
    require(source["filename"] == name, "Unexpected PyPI source archive")
    sha = digest(source["digests"]["sha256"])
    proof = fetch(f"https://pypi.org/integrity/libresbx/{version}/{name}/provenance")
    for bundle in proof["attestation_bundles"]:
        publisher = bundle["publisher"]
        if (publisher["kind"], publisher["repository"], publisher["workflow"],
                publisher["environment"]) != ("GitHub", REPO, "publish.yml", "pypi"):
            continue
        for attestation in bundle["attestations"]:
            statement = json.loads(base64.b64decode(attestation["envelope"]["statement"]))
            if statement["subject"] == [{"name": name, "digest": {"sha256": sha}}]:
                return sha
    raise SystemExit("PyPI source does not match the expected trusted publisher")


def replace(text, pattern, replacement):
    updated, count = re.subn(pattern, lambda _: replacement, text, flags=re.MULTILINE)
    require(count == 1, f"Expected one match for {pattern}, found {count}")
    return updated


def archives(release, version):
    require(release["isImmutable"] and release["tagName"] == "v" + version,
            "Archive digests require the immutable release")
    assets = {a["name"]: a["digest"] for a in release["assets"]}
    values = {}
    for triple, _, _ in PLATFORMS.values():
        value = assets[f"libresbx-{version}-{triple}.tar.gz"]
        require(value.startswith("sha256:"), "Unknown release digest")
        values[triple] = digest(value[7:])
    return values


def formula(root, version, hashes):
    path = root / "Formula/libresbx.rb"
    source = path.read_text()
    old = re.search(r'^  version "([^"]+)"$', source, re.M)[1]
    require(version_tuple(old) <= version_tuple(version), "Refusing to downgrade Homebrew")
    source = source.replace(f'  version "{old}"', f'  version "{version}"')
    for triple, sha in hashes.items():
        old_url = f"https://github.com/{REPO}/releases/download/v{old}/libresbx-{old}-{triple}.tar.gz"
        pattern = r'^( +)url "' + re.escape(old_url) + r'"\n\1sha256 "[0-9a-f]{64}"$'
        match = re.search(pattern, source, re.M)
        require(match, f"Missing Homebrew URL for {triple}")
        indent = match[1]
        url = old_url.replace(old, version)
        source = replace(source, pattern, f'{indent}url "{url}"\n{indent}sha256 "{digest(sha)}"')
    path.write_text(source)


def recipes(root, version, hashes, pypi_sha):
    path = root / "contrib/arch/PKGBUILD"
    source = path.read_text()
    old = re.search(r"^pkgver=(.*)$", source, re.M)[1]
    require(version_tuple(old) <= version_tuple(version), "Refusing to downgrade Arch")
    if old != version:
        source = replace(source, r"^pkgver=.*\npkgrel=\d+$", f"pkgver={version}\npkgrel=1")
    for cpu in ("aarch64", "x86_64"):
        sha = digest(hashes[cpu + "-unknown-linux-gnu"])
        source = replace(source, rf"^sha256sums_{cpu}=.*$", f"sha256sums_{cpu}=('{sha}')")
    path.write_text(source)
    readme = root / "README.md"
    filename = f"libresbx-{version}.tar.gz"
    text = replace(readme.read_text(), r"https://pypi\.org/project/libresbx/[\d.]+/#libresbx-[\d.]+\.tar\.gz",
                   f"https://pypi.org/project/libresbx/{version}/#{filename}")
    text = replace(text, r'https://www\.virustotal\.com/gui/file/[0-9a-f]{64}/detection "libresbx-[\d.]+\.tar\.gz"',
                   f'https://www.virustotal.com/gui/file/{digest(pypi_sha)}/detection "{filename}"')
    readme.write_text(text)
    docs = root / "docs/installation.md"
    docs.write_text(replace(docs.read_text(), r"gh release verify-asset v[\d.]+ libresbx-[\d.]+-",
                            f"gh release verify-asset v{version} libresbx-{version}-"))
