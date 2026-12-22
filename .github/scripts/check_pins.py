"""Compare every exact CI pin, including platform-specific ones, with a public feed."""
import json
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version


def pins(path):
    result = []
    for line in path.read_text().splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        pin, *hashes = line.split(" --hash=")
        if not hashes or not all(re.fullmatch(r"sha256:[0-9a-f]{64}", h) for h in hashes):
            raise ValueError(f"Expected SHA-256 hashes for {pin}")
        req = Requirement(pin)
        spec, = req.specifier
        if spec.operator != "==":
            raise ValueError(f"Expected exact pin for {req.name}")
        result.append((canonicalize_name(req.name), str(Version(spec.version))))
    if not result:
        raise ValueError("No requirements found")
    return result


def fetch(url, body=None):
    data = json.dumps(body).encode() if body else None
    request = Request(url, data, headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=40) as response:
        return json.load(response)


def osv(packages):
    queries = [{"package": {"ecosystem": "PyPI", "name": name}, "version": version}
               for name, version in packages]
    results = fetch("https://api.osv.dev/v1/querybatch", {"queries": queries})["results"]
    for (name, version), result in zip(packages, results, strict=True):
        if not isinstance(result, dict) or result.keys() - {"vulns", "next_page_token"}:
            raise ValueError(f"Unexpected OSV response for {name}")
        for entry in result.get("vulns", []):
            yield f"{name}=={version} https://osv.dev/vulnerability/{entry['id']}"
        if result.get("next_page_token"):
            yield f"Additional advisories for {name}=={version}"


def aikido(packages):
    # Aikido Safe Chain's public PyPI list includes both specific releases
    # and package-wide entries. Other classifications are outside this check.
    entries = fetch("https://malware-list.aikido.dev/malware_pypi.json")
    malware = [e for e in entries if e["reason"].upper() == "MALWARE"]
    if not malware:
        raise ValueError("Expected a populated PyPI malware feed")
    for entry in malware:
        name = canonicalize_name(entry["package_name"])
        for package, version in packages:
            if package != name:
                continue
            flagged = entry["version"]
            if flagged == "*" or Version(flagged) == Version(version):
                yield f"{name}=={version} listed as malware by Aikido"


if __name__ == "__main__":
    check = {"osv": osv, "aikido": aikido}[sys.argv[1]]
    files = (
        "requirements-test.txt",
        "requirements-fuzz.txt",
        "distribution/build.txt",
        "distribution/runtime.txt",
    )
    packages = sorted({package for name in files for package in pins(Path(name))})
    print(f"Checking {len(packages)} pinned packages against {check.__name__}")
    findings = list(check(packages))
    if findings:
        sys.exit("\n".join(findings))
    print("No matches for these versions.")
