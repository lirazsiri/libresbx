"""Pack one native payload and the matching npm command, without an install hook."""

import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tomllib

targets = {
    ("darwin", "arm64"): "darwin-arm64",
    ("linux", "x86_64"): "linux-x64-gnu",
    ("linux", "aarch64"): "linux-arm64-gnu",
}
target = targets[sys.platform, platform.machine()]
version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
metadata = {
    "version": version,
    "license": "GPL-3.0-or-later",
    "repository": {"type": "git", "url": "git+https://github.com/lirazsiri/libresbx.git"},
    "homepage": "https://github.com/lirazsiri/libresbx",
    "publishConfig": {"access": "public"},
}
scope = "@lirazsiri/libresbx-"
out = Path("artifacts").resolve()


def pack(directory, **options):
    (directory / "package.json").write_text(json.dumps({**metadata, **options}, indent=2) + "\n")
    subprocess.run(["npm", "pack", "--ignore-scripts", "--silent", "--pack-destination", str(out)],
                   cwd=directory, check=True)


native = Path("build/portable")
(native / "README.md").write_text(
    f"# LibreSBX for {target}\n\nPrivate runtime used by the [libresbx](https://www.npmjs.com/package/libresbx) command.\n"
)
pack(native, name=scope + target, os=[sys.platform], cpu=[target.split("-")[1]],
     files=["python", "licenses"], preferUnplugged=True,
     **({"libc": ["glibc"]} if sys.platform == "linux" else {}))

root = Path("build/command")
root.mkdir()
shutil.copy2("distribution/npm/cli.cjs", root / "cli.cjs")
shutil.copy2("LICENSE", root)
shutil.copy2("distribution/npm/README.md", root)
pack(root, name="libresbx", description="Run coding agents and commands in isolated microVMs",
     bin={"sbx": "cli.cjs", "libresbx": "cli.cjs"}, files=["cli.cjs"],
     engines={"node": "^22.15.0 || >=24"}, os=["darwin", "linux"], cpu=["arm64", "x64"],
     optionalDependencies={scope + name: version for name in targets.values()})

# Install both local tarballs offline. Public registry resolution is a separate release check.
check = Path("build/npm-test")
check.mkdir()
(check / "package.json").write_text('{"private":true}')
subprocess.run(["npm", "install", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
                *sorted(out.glob("*.tgz"))], cwd=check, check=True)
for name in ("sbx", "libresbx"):
    subprocess.run([check / "node_modules/.bin" / name, "--help"], check=True)
subprocess.run([check / "node_modules/.bin/sbx", "ls", "--json"], check=True)
