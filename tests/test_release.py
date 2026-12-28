"""Release guard rails exercised offline, including partial uploads."""
import gzip
import io
import json
from pathlib import Path
import runpy
import tarfile
import zipfile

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
    windows = tmp_path / "packages-windows-2025"
    windows.mkdir()
    wheel = windows / "libresbx-1.2.3-py3-none-win_amd64.whl"
    with zipfile.ZipFile(wheel, "w") as package_file:
        package_file.writestr("libresbx-1.2.3.dist-info/WHEEL", "Tag: py3-none-win_amd64")
    release["collect"](tmp_path, tmp_path / "verified", "1.2.3")
    assert (tmp_path / "verified" / wheel.name).read_bytes() == wheel.read_bytes()
    assert len(list((tmp_path / "verified").iterdir())) == 12
    extra = windows / "unexpected.whl"
    extra.touch()
    with pytest.raises(SystemExit, match="Windows x64 wheel"):
        release["collect"](tmp_path, tmp_path / "extra", "1.2.3")
    extra.unlink()
    package(directory / "libresbx-1.2.3.tgz", dict(cli, extra=True), 0)
    with pytest.raises(SystemExit, match="launchers differ"):
        release["collect"](tmp_path, tmp_path / "bad", "1.2.3")


@pytest.mark.parametrize("version,windows", [("1.1.2", False), ("1.2.0", True)])
def test_release_requires_the_expected_platforms(version, windows, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "distribution"))
    import channels

    name = f"libresbx-{version}.tar.gz"
    digest = "a" * 64
    files = [{"filename": name, "packagetype": "sdist", "digests": {"sha256": digest}}]
    for tag in ("manylinux_2_28_x86_64", "manylinux_2_28_aarch64", "macosx_14_0_arm64"):
        files.append({"filename": f"libresbx-{version}-py3-none-{tag}.whl", "packagetype": "bdist_wheel"})
    if windows:
        files.append({"filename": f"libresbx-{version}-py3-none-win_amd64.whl", "packagetype": "bdist_wheel"})
    monkeypatch.setattr(channels, "fetch", lambda url: (
        {"info": {"version": version}, "urls": files} if url.endswith("/json")
        else {"attestation_bundles": []}
    ))
    with pytest.raises(SystemExit, match="trusted publisher"):
        channels.sdist(version)
    files.pop(0)
    assert channels.sdist(version) is None
    files.append(files[-1])
    with pytest.raises(SystemExit, match="Unexpected PyPI release files"):
        channels.sdist(version)
    files.pop()
    files[-1]["filename"] = "unexpected.whl"
    with pytest.raises(SystemExit, match="Unexpected PyPI release files"):
        channels.sdist(version)


def test_refresh_retries_partial_platform_uploads(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "distribution"))
    import maintain

    uploads = iter([None, "a" * 64])
    waits = []
    monkeypatch.setattr(maintain, "sdist", lambda version: next(uploads))
    monkeypatch.setattr(maintain, "archives", lambda *args: {})
    monkeypatch.setattr(maintain, "tap_repo", Path.cwd)
    monkeypatch.setattr(maintain, "update", lambda *args: None)
    monkeypatch.setattr(maintain.time, "sleep", waits.append)
    maintain.refresh("1.2.1", {})
    assert waits == [10]


def test_render_channels_and_prepare_next_version(tmp_path, monkeypatch):
    import shutil
    root = Path(__file__).parents[1]
    monkeypatch.syspath_prepend(str(root / "distribution"))
    import channels
    import maintain

    for name in ("pyproject.toml", "sbx.1", "distribution/RELEASE.md", "contrib/arch/PKGBUILD",
                 "README.md", "docs/installation.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, tmp_path / name)
    version = "999.0.0"
    maintain.prepare(tmp_path, version, "Security update")
    assert maintain.current_version((tmp_path / "pyproject.toml").read_text()) == version
    assert "LibreSBX 999.0.0" in (tmp_path / "sbx.1").read_text()
    assert "Security update" in (tmp_path / "distribution/RELEASE.md").read_text()
    with pytest.raises(SystemExit):
        maintain.prepare(tmp_path, version, "Already tagged")
    hashes = {t: str(i) * 64 for i, (t, _, _) in enumerate(release["PLATFORMS"].values())}
    path = tmp_path / "Formula/libresbx.rb"
    path.parent.mkdir()
    path.write_text('  version "1.0.0"\n' + "".join(
        f'    url "https://github.com/lirazsiri/libresbx/releases/download/v1.0.0/libresbx-1.0.0-{t}.tar.gz"\n'
        f'    sha256 "{"a"*64}"\n' for t in hashes))
    for _ in range(2):
        channels.formula(tmp_path, version, hashes)
        channels.recipes(tmp_path, version, hashes, "f" * 64)
    assert path.read_text().count(version) == 7
    assert all(h in path.read_text() for h in hashes.values())
    pkg = (tmp_path / "contrib/arch/PKGBUILD").read_text()
    assert "pkgver=999.0.0" in pkg and "0" * 64 in pkg and "1" * 64 in pkg
    assert "f" * 64 in (tmp_path / "README.md").read_text()
    assert "v999.0.0 libresbx-999.0.0-" in (tmp_path / "docs/installation.md").read_text()
    with pytest.raises(SystemExit):
        channels.formula(tmp_path, "1.0.0", hashes)
