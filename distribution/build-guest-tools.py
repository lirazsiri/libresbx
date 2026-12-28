"""Cross-compile both static Linux guest helpers from the pinned dtach source."""

import hashlib
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "src/libresbx/vendor/dtach"
SOURCE_SHA256 = "32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3"


def verify(directory):
    expected = runpy.run_path(str(ROOT / "src/libresbx/dtach_payload.py"))
    for name, key in (("dtach", "DTACH_SHA256"), ("dtach-aarch64", "DTACH_AARCH64_SHA256")):
        path = directory / name
        if (path.is_symlink() or not path.is_file()
                or (sys.platform != "win32" and not path.stat().st_mode & 0o111)
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected[key]):
            raise SystemExit(f"Invalid {name} payload. Rebuild with python distribution/build-guest-tools.py")


def build(*, reuse=False):
    source = VENDOR / "dtach-0.9.tar.gz"
    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise SystemExit("dtach source checksum mismatch")

    if reuse and all((VENDOR / name).is_file() for name in ("dtach", "dtach-aarch64")):
        verify(VENDOR)
        return

    with tempfile.TemporaryDirectory(dir=VENDOR) as directory:
        work = Path(directory)
        with tarfile.open(source) as archive:
            for name in ("attach.c", "master.c", "main.c", "dtach.h"):
                (work / name).write_bytes(archive.extractfile(f"dtach-0.9/{name}").read())
        shutil.copyfile(VENDOR / "config.h", work / "config.h")
        # The version banner must not depend on the build date or time zone.
        main = work / "main.c"
        main.write_bytes(main.read_bytes().replace(b"__DATE__", b'"Jan  1 1970"')
                         .replace(b"__TIME__", b'"00:00:00"'))

        for cpu, filename in (("x86_64", "dtach"), ("aarch64", "dtach-aarch64")):
            subprocess.run([
                sys.executable, "-m", "ziglang", "cc", "-target", f"{cpu}-linux-musl",
                "-Os", "-static", "-fno-pie", "-no-pie", "-s", "-W", "-Wall", "-I.",
                "attach.c", "master.c", "main.c", "-lutil", "-o", filename,
            ], cwd=work, check=True)
        verify(work)
        for filename in ("dtach", "dtach-aarch64"):
            (work / filename).replace(VENDOR / filename)


if __name__ == "__main__":
    build()
