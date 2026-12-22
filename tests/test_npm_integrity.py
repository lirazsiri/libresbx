"""Verify the published package check offline with synthetic release assets."""

import base64
import hashlib
import io
import json
from pathlib import Path
import runpy
import tarfile

import pytest

VERIFY = Path(__file__).resolve().parents[1] / "distribution/npm/verify.py"


@pytest.fixture
def release(tmp_path, monkeypatch):
    module = runpy.run_path(str(VERIFY))
    monkeypatch.chdir(tmp_path)
    def pack(command, **kwargs):
        assert command[:2] == ["npm", "pack"]

    monkeypatch.setattr(module["subprocess"], "run", pack)
    monkeypatch.setattr(module["sys"], "platform", "linux")
    monkeypatch.setattr(module["platform"], "machine", lambda: "x86_64")
    dependencies = {module["SCOPE"] + target: "1.0.0" for target in module["TARGETS"].values()}
    subjects = []
    for name in ("libresbx", *dependencies):
        filename = f"{name.lstrip('@').replace('/', '-')}-1.0.0.tgz"
        manifest = {"name": name, "version": "1.0.0"}
        if name == "libresbx":
            manifest["optionalDependencies"] = dependencies
        with tarfile.open(filename, "w:gz") as archive:
            data = json.dumps(manifest).encode()
            entry = tarfile.TarInfo("package/package.json")
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
        digest = hashlib.sha256(Path(filename).read_bytes()).hexdigest()
        subjects.append({"name": filename, "digest": {"sha256": digest}})
    return module["prepare"], subjects


def test_registry_lock_and_native_global_archives(release):
    prepare, subjects = release
    archives = prepare("1.0.0", subjects)
    assert [p.name for p in archives] == [
        "libresbx-1.0.0.tgz", "lirazsiri-libresbx-linux-x64-gnu-1.0.0.tgz",
    ]
    packages = json.loads(Path("package-lock.json").read_text())["packages"]
    assert len(packages) == 5
    for name, entry in packages.items():
        if name:
            filename = name.removeprefix("node_modules/").lstrip("@").replace("/", "-") + "-1.0.0.tgz"
            digest = hashlib.sha512(Path(filename).read_bytes()).digest()
            assert entry["integrity"] == "sha512-" + base64.b64encode(digest).decode()
            assert entry["resolved"].startswith("https://registry.npmjs.org/")


@pytest.mark.parametrize("index", range(4))
def test_reject_changed_registry_archive_before_install(release, index):
    prepare, subjects = release
    Path(subjects[index]["name"]).write_bytes(b"different")
    with pytest.raises(ValueError, match="differs from the immutable release"):
        prepare("1.0.0", subjects)
    assert not Path("package-lock.json").exists()


@pytest.mark.parametrize("repository, tag", [
    ("lirazsiri/libresbx", "v1.1.1"),
    ("other/libresbx", "v1.1.1"),
    ("lirazsiri/libresbx", "v1.1.1/other"),
    ("lirazsiri/libresbx", "--help"),
])
def test_version_comes_from_the_verified_release(repository, tag):
    version = runpy.run_path(str(VERIFY))["release_version"]
    predicate = {"repository": repository, "tag": tag}
    if repository == "lirazsiri/libresbx" and tag == "v1.1.1":
        assert version(predicate) == "1.1.1"
    else:
        with pytest.raises(ValueError, match="Unexpected release"):
            version(predicate)
