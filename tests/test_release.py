"""Release guard rails exercised offline, including partial uploads."""
import gzip
import io
import json
from pathlib import Path
import runpy
import tarfile

import pytest

release = runpy.run_path(str(Path(__file__).parents[1] / "distribution/release.py"))


@pytest.mark.parametrize("version", ["v1.2.3", "1.2.3rc1", "0.12", "01.0.0", "../1.2.3"])
def test_release_rejects_ambiguous_versions(version):
    with pytest.raises(SystemExit):
        release["version_tuple"](version)


def test_upload_resumes_only_for_matching_files_and_target(tmp_path):
    tmp_path = tmp_path / "assets"
    tmp_path.mkdir()
    (tmp_path / "file").write_bytes(b"example")
    draft = {"targetCommitish": "abc", "assets": []}
    missing = release["missing_assets"]
    assert missing(draft, tmp_path, "abc") == ["file"]
    draft["assets"].append(dict(name="file", size=7, state="uploaded",
                                digest="sha256:" + release["checksums"](tmp_path)["file"]))
    assert missing(draft, tmp_path, "abc") == []
    with pytest.raises(SystemExit):
        missing(draft, tmp_path, "def")
    (tmp_path / "file").write_bytes(b"changed")
    with pytest.raises(SystemExit):
        missing(draft, tmp_path, "abc")


def package(path, metadata, stamp):
    with gzip.GzipFile(str(path), "wb", mtime=stamp) as stream:
        with tarfile.open(fileobj=stream, mode="w") as archive:
            data = json.dumps(metadata).encode()
            member = tarfile.TarInfo("package/package.json")
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))


def test_collect_checks_platforms_and_compares_launchers_across_runners(tmp_path):
    platforms = release["PLATFORMS"]
    cli = dict(name="libresbx", version="1.2.3", optionalDependencies={
        f"@lirazsiri/libresbx-{p}": "1.2.3" for _, p, _ in platforms.values()
    })
    for i, (runner, (triple, platform, deb)) in enumerate(platforms.items()):
        directory = tmp_path / ("packages-" + runner)
        directory.mkdir()
        (directory / f"libresbx-1.2.3-{triple}.tar.gz").write_bytes(b"archive")
        if deb:
            (directory / f"libresbx_1.2.3_{deb}.deb").write_bytes(b"deb")
            (directory / f"libresbx-1.2.3-1.{triple.split('-')[0]}.rpm").write_bytes(b"rpm")
        package(directory / f"lirazsiri-libresbx-{platform}-1.2.3.tgz",
                dict(name=f"@lirazsiri/libresbx-{platform}", version="1.2.3"), i)
        package(directory / "libresbx-1.2.3.tgz", cli, i)
    release["collect"](tmp_path, tmp_path / "verified", "1.2.3")
    assert len(list((tmp_path / "verified").iterdir())) == 11
    package(directory / "libresbx-1.2.3.tgz", dict(cli, extra=True), 0)
    with pytest.raises(SystemExit, match="launchers differ"):
        release["collect"](tmp_path, tmp_path / "bad", "1.2.3")
