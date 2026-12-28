"""Offline wheel and console-script smoke coverage."""

import hashlib
import os
import platform
import posixpath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import venv
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from conftest import REPO_ROOT
from packaging.requirements import Requirement
from setuptools.config.pyprojecttoml import load_file

EXPECTED_PLATFORM = (
    ("macosx_14_0_arm64" if platform.machine() == "arm64" else "macosx_10_15_x86_64")
    if sys.platform == "darwin"
    else ("manylinux_2_28_aarch64" if platform.machine() in {"arm64", "aarch64"} else "manylinux_2_28_x86_64")
)
EXPECTED_VERSION = load_file(REPO_ROOT / "pyproject.toml")["project"]["version"]
DTACH_SHA256 = "524be51a0dbb24d13d548bf653787d0a54a5d0810bab6112de7d39bef7ee6ad1"
DTACH_DISTRIBUTED_FILES = (
    "COPYING",
    "ZIG-LICENSE",
    "MUSL-COPYRIGHT",
    "config.h",
    "README.md",
    "dtach",
    "dtach-aarch64",
    "dtach-0.9.tar.gz",
)
SDIST_GUIDES = (
    "docs/credential-isolation.md",
    "docs/sync-hooks.md",
)
SDIST_SYNC_HOOK_EXAMPLE = "examples/sync-hooks/genie_db_sync.py"


def _run(command, **kwargs):
    return subprocess.run(command, capture_output=True, text=True, check=True, **kwargs)


def _assert_local_markdown_links_resolve(archive, root):
    members = {
        name.removeprefix(f"{root}/"): member
        for member in archive.getmembers()
        if (name := member.name).startswith(f"{root}/")
    }
    pending = {
        name
        for name in members
        if name == "README.md" or (name.startswith("docs/") and name.endswith(".md"))
    }
    checked = set()

    while pending:
        document_name = pending.pop()
        checked.add(document_name)
        document = archive.extractfile(members[document_name])
        assert document is not None
        for target in re.findall(rb"\[[^]]*\]\(([^)]+)\)", document.read()):
            link = urlsplit(target.decode())
            if link.scheme or link.netloc or not link.path or link.path.startswith("/"):
                continue
            resolved = posixpath.normpath(
                posixpath.join(posixpath.dirname(document_name), link.path)
            )
            assert resolved != ".." and not resolved.startswith("../")
            assert resolved in members
            if resolved.endswith(".md") and resolved not in checked:
                pending.add(resolved)


def test_build_from_git_sources_and_reject_corruption(tmp_path):
    for file in ("pyproject.toml", "setup.py", "README.md", "LICENSE"):
        shutil.copy2(REPO_ROOT / file, tmp_path)
    shutil.copytree(REPO_ROOT / "src", tmp_path / "src",
                    ignore=shutil.ignore_patterns("*.egg-info", "__pycache__"))
    builder = "distribution/build-guest-tools.py"
    (tmp_path / "distribution").mkdir()
    shutil.copy2(REPO_ROOT / builder, tmp_path / builder)
    vendor = tmp_path / "src/libresbx/vendor/dtach"
    for name in ("dtach", "dtach-aarch64"):
        (vendor / name).unlink(missing_ok=True)

    def wheel():
        return subprocess.run(
            [sys.executable, "-O", "-c",
             "from setuptools.build_meta import build_wheel; build_wheel('dist')"],
            cwd=tmp_path, capture_output=True, text=True,
        )

    archive = vendor / "dtach-0.9.tar.gz"
    original = archive.read_bytes()
    archive.write_bytes(b"invalid source")
    result = wheel()
    assert result.returncode != 0 and "dtach source checksum mismatch" in result.stderr
    archive.write_bytes(original)
    result = wheel()
    assert result.returncode == 0, result.stderr
    from libresbx.dtach_payload import DTACH_AARCH64_SHA256
    with zipfile.ZipFile(next((tmp_path / "dist").glob("*.whl"))) as package:
        for name, digest in (("dtach", DTACH_SHA256), ("dtach-aarch64", DTACH_AARCH64_SHA256)):
            member, = [item for item in package.namelist() if item.endswith("/vendor/dtach/" + name)]
            assert hashlib.sha256(package.read(member)).hexdigest() == digest

    (vendor / "dtach-aarch64").write_bytes(b"tampered")
    result = wheel()
    assert result.returncode != 0 and "Invalid dtach-aarch64 payload" in result.stderr


def test_declared_minimum_setuptools_supports_selected_wheel_command():
    configuration = load_file(REPO_ROOT / "pyproject.toml")
    build_requirement = Requirement(configuration["build-system"]["requires"][0])
    test_requirement = next(
        Requirement(value)
        for value in configuration["project"]["optional-dependencies"]["test"]
        if value.startswith("setuptools")
    )

    # The source-only packaging test compiles in the developer environment,
    # outside the temporary PEP 517 environment used for editable installs.
    zig = "ziglang==0.17.1; sys_platform != 'win32'"
    assert zig in configuration["build-system"]["requires"]
    assert zig in configuration["project"]["optional-dependencies"]["test"]
    assert zig in configuration["dependency-groups"]["dev"]
    for lock in ("distribution/build.txt", "requirements-test.txt"):
        assert zig.split(";")[0] + " --hash=sha256:" in (REPO_ROOT / lock).read_text()

    assert build_requirement.name == "setuptools"
    assert str(build_requirement.specifier) == ">=70.1"
    assert test_requirement == build_requirement
    from setuptools.command.bdist_wheel import bdist_wheel

    assert bdist_wheel.__name__ == "bdist_wheel"


def test_man_page_version_matches_project_metadata():
    pyproject = (REPO_ROOT / "pyproject.toml").read_text()
    project_match = re.search(
        r"(?ms)^\[project\]\s*$\n(?P<body>.*?)(?=^\[|\Z)",
        pyproject,
    )
    assert project_match is not None
    version_match = re.search(
        r'(?m)^version\s*=\s*"(?P<version>[^"]+)"\s*$',
        project_match.group("body"),
    )
    assert version_match is not None

    manual = (REPO_ROOT / "sbx.1").read_text()
    title_match = re.match(
        r'^\.TH LIBRESBX 1 "[^"]+" "LibreSBX (?P<version>[^"]+)" '
        r'"User Commands"$',
        manual.splitlines()[0],
    )
    assert title_match is not None
    assert version_match.group("version") == EXPECTED_VERSION
    assert title_match.group("version") == version_match.group("version")


def test_install_man_refreshes_both_manual_names(tmp_path):
    man_dir = tmp_path / "share" / "man" / "man1"

    _run(
        ["make", "install-man", f"MANDIR={man_dir}"],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/bin:/bin"},
    )

    source = (REPO_ROOT / "sbx.1").read_bytes()
    assert (man_dir / "sbx.1").read_bytes() == source
    assert (man_dir / "libresbx.1").read_bytes() == source


def test_installed_manual_renders_local_command_reference_at_supported_widths(
    tmp_path,
):
    renderer = shutil.which("groff")
    if renderer is None:
        return
    man_dir = tmp_path / "share" / "man" / "man1"
    _run(
        ["make", "install-man", f"MANDIR={man_dir}"],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/bin:/bin"},
    )

    for width in (72, 80):
        for name in ("sbx.1", "libresbx.1"):
            rendered = _run(
                [
                    renderer,
                    "-man",
                    f"-rLL={width}n",
                    f"-rLT={width}n",
                    "-Tutf8",
                    str(man_dir / name),
                ]
            )
            assert rendered.stderr == ""
            prose = re.sub(r"\x1b\[[0-9;]*m", "", rendered.stdout)
            prose = " ".join(prose.split())
            assert "COMMAND REFERENCE" in prose
            assert "Selecting sandboxes" in prose
            assert "Reusing sandboxes" in prose
            assert "HOST CLIPBOARD PASTE" in prose
            assert "docs/credential-isolation.md" in prose
            for collapsed in (
                "sbx--save",
                "sbxsync",
                "sbxexec",
                "sbxrm",
                "sbxcp",
                "SELECTORselects",
                "optionand",
            ):
                assert collapsed not in prose


def test_install_docs_do_not_promise_that_pipx_installs_the_manual():
    readme = (REPO_ROOT / "README.md").read_text()
    makefile = (REPO_ROOT / "Makefile").read_text()

    assert "make install" in readme
    assert "For pipx development, use `make install`" in readme
    assert "`make install-man` installs manuals." in readme
    assert "install: install-cli install-man" in makefile
    assert "pipx install --force ." in makefile


def test_make_test_requires_explicit_bootstrap_without_network(tmp_path):
    missing_environment = tmp_path / "missing-test-environment"
    completed = subprocess.run(
        ("make", "test", f"TEST_VENV={missing_environment}"),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert completed.returncode == 2
    assert "run 'make test-bootstrap'" in completed.stderr
    assert not missing_environment.exists()


def test_test_bootstrap_is_explicit_and_exactly_constrained():
    makefile = (REPO_ROOT / "Makefile").read_text()
    requirements = [
        line
        for line in (REPO_ROOT / "requirements-test.txt").read_text().splitlines()
        if line and not line.startswith("#")
    ]

    assert "test-bootstrap:" in makefile
    test_recipe = makefile.split("\ntest:\n", 1)[1]
    assert "pip install" not in test_recipe
    assert "--upgrade" not in makefile
    assert "Test environment is stale" in test_recipe
    assert "requirements-test.txt" in makefile
    assert requirements
    for raw in requirements:
        pin, *hashes = raw.split(" --hash=")
        assert hashes and all(re.fullmatch(r"sha256:[0-9a-f]{64}", h) for h in hashes), raw
        requirement = Requirement(pin)
        assert len(requirement.specifier) == 1, raw
        specifier, = requirement.specifier
        assert specifier.operator == "==", raw


def test_sdist_contains_rebuild_inputs_and_builds_same_platform_payload(tmp_path):
    distributions = tmp_path / "dist"
    unpacked = tmp_path / "unpacked"
    wheels = tmp_path / "wheels"
    distributions.mkdir()
    unpacked.mkdir()
    wheels.mkdir()
    script = """
import pathlib
import sys
from setuptools.build_meta import build_sdist
print(build_sdist(str(pathlib.Path(sys.argv[1]).resolve())))
"""
    built = _run(
        [sys.executable, "-I", "-c", script, str(distributions)],
        cwd=REPO_ROOT,
        env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    sdist = distributions / built.stdout.strip().splitlines()[-1]
    with tarfile.open(sdist) as archive:
        names = archive.getnames()
        root = names[0].split("/", 1)[0]
        for required in DTACH_DISTRIBUTED_FILES:
            member_name = f"{root}/src/libresbx/vendor/dtach/{required}"
            assert member_name in names
            member = archive.extractfile(member_name)
            assert member is not None
            assert member.read() == (
                REPO_ROOT / "src/libresbx/vendor/dtach" / required
            ).read_bytes()
        root_license = archive.extractfile(f"{root}/LICENSE")
        assert root_license is not None
        assert root_license.read() == (REPO_ROOT / "LICENSE").read_bytes()
        for guide in SDIST_GUIDES:
            member = archive.extractfile(f"{root}/{guide}")
            assert member is not None
            assert member.read() == (REPO_ROOT / guide).read_bytes()
        example_name = f"{root}/{SDIST_SYNC_HOOK_EXAMPLE}"
        example_member = archive.getmember(example_name)
        example = archive.extractfile(example_member)
        assert example is not None
        example_source = REPO_ROOT / SDIST_SYNC_HOOK_EXAMPLE
        assert example.read() == example_source.read_bytes()
        expected_mode = stat.S_IMODE(example_source.stat().st_mode)
        assert expected_mode & 0o111
        assert example_member.mode == expected_mode
        _assert_local_markdown_links_resolve(archive, root)
        archive.extractall(unpacked, filter="data")

    wheel_script = """
import pathlib
import sys
from setuptools.build_meta import build_wheel
print(build_wheel(str(pathlib.Path(sys.argv[1]).resolve())))
"""
    wheel_built = _run(
        [sys.executable, "-I", "-c", wheel_script, str(wheels)],
        cwd=unpacked / root,
        env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    wheel = wheels / wheel_built.stdout.strip().splitlines()[-1]
    assert wheel.name == f"libresbx-{EXPECTED_VERSION}-py3-none-{EXPECTED_PLATFORM}.whl"
    with zipfile.ZipFile(wheel) as archive:
        payload_name = next(
            name
            for name in archive.namelist()
            if name.endswith("/libresbx/vendor/dtach/dtach")
        )
        assert archive.read(payload_name) == (
            REPO_ROOT / "src/libresbx/vendor/dtach/dtach"
        ).read_bytes()


def test_packaged_readme_stays_a_concise_entrypoint_to_deeper_guides():
    readme = (REPO_ROOT / "README.md").read_text()

    assert len(readme.split()) <= 2000
    assert readme.index("## Quick start") < readme.index("## Command reference")
    assert readme.index("## Command reference") < readme.index(
        "## Work with a sandbox"
    )
    assert "[Credential isolation](docs/credential-isolation.md)" in readme
    assert (REPO_ROOT / "docs" / "credential-isolation.md").is_file()
    assert "guide](docs/sync-hooks.md)" in readme
    assert (REPO_ROOT / "docs" / "sync-hooks.md").is_file()
    assert "complete syntax, matching rules" in " ".join(readme.split())
    assert "live in `man sbx`" in readme
    for implementation_detail in (
        "first request injects the packaged fallback",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "case ${XDG_CONFIG_HOME-}",
        "duplicate hook names",
    ):
        assert implementation_detail not in readme


def test_wheel_installs_entry_points_without_network(tmp_path):
    source = tmp_path / "source"
    wheelhouse = tmp_path / "wheelhouse"
    environment = tmp_path / "venv"
    smoke_cwd = tmp_path / "outside-source"
    source.mkdir()
    wheelhouse.mkdir()
    smoke_cwd.mkdir()
    shutil.copy2(REPO_ROOT / "pyproject.toml", source / "pyproject.toml")
    shutil.copy2(REPO_ROOT / "setup.py", source / "setup.py")
    shutil.copy2(REPO_ROOT / "README.md", source / "README.md")
    shutil.copy2(REPO_ROOT / "LICENSE", source / "LICENSE")
    (source / "distribution").mkdir()
    shutil.copy2(REPO_ROOT / "distribution/build-guest-tools.py", source / "distribution")
    shutil.copytree(REPO_ROOT / "src", source / "src")

    build_script = """
import pathlib
import sys
import wheel
from setuptools.build_meta import build_wheel

wheel_dir = pathlib.Path(sys.argv[1]).resolve()
name = build_wheel(str(wheel_dir))
print((wheel_dir / name).resolve())
"""
    built = _run(
        [sys.executable, "-I", "-c", build_script, str(wheelhouse)],
        cwd=source,
        env={"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"},
    )
    wheel_path = Path(built.stdout.strip().splitlines()[-1])
    assert wheel_path.is_file()
    assert wheel_path.parent == wheelhouse
    project_version = load_file(REPO_ROOT / "pyproject.toml")["project"]["version"]
    with zipfile.ZipFile(wheel_path) as archive:
        names = set(archive.namelist())
        metadata_name = next(
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = archive.read(metadata_name).decode()
        wheel_name = next(
            name for name in archive.namelist() if name.endswith(".dist-info/WHEEL")
        )
        wheel_metadata = archive.read(wheel_name).decode()
        payload_name = next(
            name
            for name in names
            if name.endswith("/libresbx/vendor/dtach/dtach")
        )
        packaged_dtach = archive.read(payload_name)
        assert any(name.endswith("/libresbx/port_forwards.py") for name in names)
        assert any(
            name.endswith("/libresbx/port_forward_helper.py") for name in names
        )
        for required in DTACH_DISTRIBUTED_FILES:
            suffix = f"/libresbx/vendor/dtach/{required}"
            packaged_name = next(name for name in names if name.endswith(suffix))
            assert archive.read(packaged_name) == (
                REPO_ROOT / "src/libresbx/vendor/dtach" / required
            ).read_bytes()
        dist_info = wheel_name.rsplit("/", 1)[0]
        license_names = names & {
            f"{dist_info}/LICENSE",
            f"{dist_info}/licenses/LICENSE",
        }
        assert len(license_names) == 1
        license_name = license_names.pop()
        assert archive.read(license_name) == (REPO_ROOT / "LICENSE").read_bytes()
    assert project_version == EXPECTED_VERSION
    assert wheel_path.name.startswith(f"libresbx-{project_version}-")
    assert wheel_path.name == (
        f"libresbx-{project_version}-py3-none-{EXPECTED_PLATFORM}.whl"
    )
    assert "Root-Is-Purelib: false\n" in wheel_metadata
    assert f"Tag: py3-none-{EXPECTED_PLATFORM}\n" in wheel_metadata
    assert packaged_dtach == (
        REPO_ROOT / "src/libresbx/vendor/dtach/dtach"
    ).read_bytes()
    assert f"Version: {project_version}\n" in metadata
    assert "requires-dist: docker" not in metadata.casefold()

    venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / "bin" / "python"
    _run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            str(wheel_path),
        ],
        cwd=smoke_cwd,
        env={"PATH": "/usr/bin:/bin", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
    )

    installed_payload = _run(
        [
            str(python),
            "-I",
            "-c",
            "from libresbx.dtach_payload import resolve_dtach_payload;"
            "import hashlib;"
            "p=resolve_dtach_payload(architecture='x86_64');"
            "print(hashlib.sha256(p.read_bytes()).hexdigest())",
        ],
        cwd=smoke_cwd,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert installed_payload.stdout.strip() == (
        DTACH_SHA256
    )

    smoke_env = os.environ.copy()
    smoke_env.pop("PYTHONPATH", None)
    smoke_home = tmp_path / "smoke-home"
    smoke_env["HOME"] = str(smoke_home)
    smoke_env["PATH"] = os.pathsep.join(
        (str(environment / "bin"), "/usr/bin", "/bin")
    )
    top_level_help = {}
    for entry_point in ("libresbx", "sbx"):
        result = _run(
            [str(environment / "bin" / entry_point), "--help"],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert result.stdout.startswith("Usage: sbx [OPTIONS] [DIRECTORY]")
        assert "libresbx [OPTIONS]" not in result.stdout
        assert "Commands:" in result.stdout
        assert "Run options:" in result.stdout
        assert "Invocation-only options" in result.stdout
        assert "--template SELECTOR" in result.stdout
        assert "run       Run a template or command" in result.stdout
        assert "sync      Synchronize managed isolated workspaces" in result.stdout
        assert "git-sync" not in result.stdout
        assert "Microsandbox" in result.stdout
        assert "the run command is implicit" in result.stdout
        assert "See 'man sbx' for command details" in result.stdout
        assert len(result.stdout.splitlines()) <= 53
        top_level_help[entry_point] = result.stdout
    assert top_level_help["libresbx"] == top_level_help["sbx"]

    helper_help = _run(
        [
            str(environment / "bin" / "python"),
            "-m",
            "libresbx.port_forward_helper",
            "--help",
        ],
        cwd=smoke_cwd,
        env=smoke_env,
    )
    assert helper_help.stdout.startswith(
        "usage: python -m libresbx.port_forward_helper"
    )
    ports_help = _run(
        [str(environment / "bin" / "sbx"), "ports", "--help"],
        cwd=smoke_cwd,
        env=smoke_env,
    )
    assert ports_help.stdout.startswith("Usage: sbx ports")
    assert "--publish SPEC" in ports_help.stdout

    fake_msb = smoke_home / ".local" / "bin" / "msb"
    provider_log = tmp_path / "provider.log"
    fake_msb.parent.mkdir(parents=True)
    fake_msb.write_text(
        "#!/bin/sh\n"
        "printf '%s\\n' \"$*\" >> \"$MSB_LOG\"\n"
        "if [ \"$1\" = --version ]; then printf 'msb 0.6.6\\n'; exit 0; fi\n"
        "printf 'provider:%s\\n' \"$*\"\n"
    )
    fake_msb.chmod(0o700)
    smoke_env["MSB_LOG"] = str(provider_log)
    lifecycle_outputs = {}
    local_help_outputs = {}
    list_help_outputs = {}
    unsupported_outputs = {}
    unknown_previews = {}
    for entry_point in ("libresbx", "sbx"):
        calls_before = (
            provider_log.read_text().splitlines() if provider_log.exists() else []
        )
        lifecycle = _run(
            [str(environment / "bin" / entry_point), "version"],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert lifecycle.stdout == "msb 0.6.6\n"
        lifecycle_outputs[entry_point] = lifecycle.stdout
        calls_after_lifecycle = provider_log.read_text().splitlines()
        assert calls_after_lifecycle == [*calls_before, "--version"]

        local_help = _run(
            [str(environment / "bin" / entry_point), "exec", "--help"],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert local_help.stdout.startswith("Usage: sbx exec")
        assert provider_log.read_text().splitlines() == calls_after_lifecycle
        local_help_outputs[entry_point] = local_help.stdout

        sync_help = _run(
            [str(environment / "bin" / entry_point), "sync", "--help"],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert sync_help.stdout.startswith(
            "Usage: sbx sync [SELECTOR] [--all]"
        )
        assert (
            "synchronization hooks run after the selected direction"
            in sync_help.stdout
        )
        assert provider_log.read_text().splitlines() == calls_after_lifecycle

        removed_sync = subprocess.run(
            [str(environment / "bin" / entry_point), "git-sync"],
            capture_output=True,
            text=True,
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert removed_sync.returncode != 0
        assert "'git-sync' was renamed to 'sync'" in removed_sync.stderr
        assert provider_log.read_text().splitlines() == calls_after_lifecycle

        shipped_client = _run(
            [
                str(python),
                "-I",
                "-c",
                "from libresbx.sync_client import copy_from,copy_to,popen,run;"
                "print('sync-client-shipped')",
            ],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert shipped_client.stdout == "sync-client-shipped\n"

        list_help = _run(
            [str(environment / "bin" / entry_point), "ls", "--help"],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert list_help.stdout.startswith("Usage: sbx ls")
        assert "--json          Print enriched JSON" in list_help.stdout
        assert "-q, --quiet     Print sanitized names only" in list_help.stdout
        assert "--verbose" not in list_help.stdout
        assert "mutually exclusive" in list_help.stdout
        assert provider_log.read_text().splitlines() == calls_after_lifecycle
        list_help_outputs[entry_point] = list_help.stdout

        unsupported = subprocess.run(
            [str(environment / "bin" / entry_point), "create"],
            capture_output=True,
            text=True,
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert unsupported.returncode == 1
        assert "translation-only boundary" in unsupported.stderr
        assert "use 'sbx run ...'" in unsupported.stderr
        assert provider_log.read_text().splitlines() == calls_after_lifecycle
        unsupported_outputs[entry_point] = unsupported.stderr

        preview = _run(
            [
                str(environment / "bin" / entry_point),
                "--dry-run",
                "tool-not-known-to-compat",
                "unchanged-argument",
            ],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        assert ".libresbx" not in preview.stdout
        assert shlex.split(preview.stdout.split("# execute\n", 1)[1])[-2:] == [
            "tool-not-known-to-compat",
            "unchanged-argument",
        ]
        assert provider_log.read_text().splitlines() == calls_after_lifecycle
        unknown_previews[entry_point] = preview.stdout

        for template_name, yolo in (
            (
                "codex",
                "--dangerously-bypass-approvals-and-sandbox",
            ),
            (
                "claude",
                "--dangerously-skip-permissions",
            ),
        ):
            profile_preview = _run(
                [
                    str(environment / "bin" / entry_point),
                    "--cpus",
                    "2",
                    "--memory",
                    "2G",
                    "--dry-run",
                    "run",
                    template_name,
                    "argument with spaces",
                ],
                cwd=smoke_cwd,
                env=smoke_env,
            )
            assert "# environment-template" in profile_preview.stdout
            assert "# resolved-file '<builtin>'" in profile_preview.stdout
            execute_line = profile_preview.stdout.split("# execute\n", 1)[1]
            execute_argv = shlex.split(execute_line)
            assert execute_argv[-1] == "argument with spaces"
            assert execute_argv.index(template_name) < execute_argv.index(yolo)
            assert execute_argv.index(yolo) < len(execute_argv) - 1
            assert provider_log.read_text().splitlines() == calls_after_lifecycle

    assert lifecycle_outputs["libresbx"] == lifecycle_outputs["sbx"]
    assert local_help_outputs["libresbx"] == local_help_outputs["sbx"]
    assert list_help_outputs["libresbx"] == list_help_outputs["sbx"]
    assert unsupported_outputs["libresbx"] == unsupported_outputs["sbx"]
    assert unknown_previews["libresbx"] == unknown_previews["sbx"]

    xdg = tmp_path / "smoke-xdg"
    copy_source = tmp_path / "packaged source"
    copy_source.write_text("packaged fixture\n")
    template = xdg / "libresbx" / "templates" / "packaged-tools"
    template.parent.mkdir(parents=True)
    image = f"example.invalid/runtime@sha256:{'a' * 64}"
    destination = "/usr/local/libexec/packaged tool"
    template.write_text(
        f"FROM {image}\nINCLUDE packaged-common\n"
        "RUN printf '%s\\n' packaged > /tmp/packaged\n"
        'ENTRYPOINT ["true", "--fixed"]\n'
    )
    (template.parent / "packaged-common").write_text(
        f'COPY "{copy_source}" "{destination}"\n'
        "ENV PACKAGE_TOKEN=literal-package-secret\n"
    )
    smoke_env["XDG_CONFIG_HOME"] = str(xdg)
    resolved = _run(
        [
            str(python),
            "-I",
            "-c",
            (
                "import sys; "
                "from libresbx.environment_templates import resolve_template; "
                "print(resolve_template(sys.argv[1], cwd=sys.argv[2], "
                "home=sys.argv[3], xdg_config_home=sys.argv[4]).digest)"
            ),
            "packaged-tools",
            str(smoke_cwd),
            str(smoke_home),
            str(xdg),
        ],
        cwd=smoke_cwd,
        env=smoke_env,
    )
    expected_digest = resolved.stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{64}", expected_digest)

    previews = {}
    for entry_point in ("libresbx", "sbx"):
        preview = _run(
            [
                str(environment / "bin" / entry_point),
                "--dry-run",
                "packaged-tools",
                "argument with spaces",
            ],
            cwd=smoke_cwd,
            env=smoke_env,
        )
        previews[entry_point] = preview.stdout
        diagnostic_lines = preview.stdout.splitlines()
        assert shlex.split(
            next(
                line
                for line in diagnostic_lines
                if line.startswith("# resolved-file ")
            )
        ) == ["#", "resolved-file", str(template)]
        assert shlex.split(
            next(line for line in diagnostic_lines if line.startswith("# digest "))
        ) == ["#", "digest", expected_digest]
        assert shlex.split(
            next(
                line
                for line in diagnostic_lines
                if line.startswith("# effective-image ")
            )
        ) == ["#", "effective-image", image]

        create_line = preview.stdout.split("# create-if-missing\n", 1)[1].split(
            "\n\n", 1
        )[0]
        create_argv = shlex.split(create_line)
        assert create_argv[0:2] == [str(fake_msb), "create"]
        assert create_argv.count("--copy-file") == 1
        copy_index = create_argv.index("--copy-file")
        assert create_argv[copy_index + 1] == f"{copy_source}:{destination}"
        assert "--copy-dir" not in create_argv
        assert create_argv[-1] == image
        assert "RUN 'printf" in preview.stdout
        assert "# environment-template" in preview.stdout
        assert "# entrypoint" in preview.stdout
        assert "ENV PACKAGE_TOKEN '<redacted>'" in preview.stdout
        assert "literal-package-secret" not in preview.stdout
        assert "# prepare-if-needed 3" in preview.stdout
        assert "# mark-template-ready" not in preview.stdout
        execute_line = preview.stdout.split("# execute\n", 1)[1].splitlines()[0]
        execute_argv = shlex.split(execute_line)
        assert execute_argv[-3:] == ["true", "--fixed", "argument with spaces"]

    assert previews["libresbx"] == previews["sbx"]

    imported = _run(
        [
            str(python),
            "-I",
            "-c",
            "import pathlib, libresbx; print(pathlib.Path(libresbx.__file__).resolve())",
        ],
        cwd=smoke_cwd,
        env=smoke_env,
    )
    assert str(environment.resolve()) in imported.stdout.strip()
    assert str(REPO_ROOT.resolve()) not in imported.stdout.strip()

    installed_version = _run(
        [
            str(python),
            "-I",
            "-c",
            "from importlib.metadata import version; print(version('libresbx'))",
        ],
        cwd=smoke_cwd,
        env=smoke_env,
    )
    assert installed_version.stdout == f"{EXPECTED_VERSION}\n"


@pytest.mark.parametrize("host_platform", ["win_arm64", "linux_aarch64"])
def test_wheel_tag_does_not_inherit_host_platform(tmp_path, host_platform):
    source = tmp_path / "source"
    wheelhouse = tmp_path / "wheelhouse"
    source.mkdir()
    wheelhouse.mkdir()
    for filename in ("pyproject.toml", "setup.py", "README.md", "LICENSE"):
        shutil.copy2(REPO_ROOT / filename, source / filename)
    (source / "distribution").mkdir()
    shutil.copy2(REPO_ROOT / "distribution/build-guest-tools.py", source / "distribution")
    shutil.copytree(REPO_ROOT / "src", source / "src")
    script = """
import pathlib
import sys
from setuptools.build_meta import build_wheel
print(build_wheel(str(pathlib.Path(sys.argv[1]).resolve())))
"""
    built = _run(
        [sys.executable, "-I", "-c", script, str(wheelhouse)],
        cwd=source,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONDONTWRITEBYTECODE": "1",
            "_PYTHON_HOST_PLATFORM": host_platform,
        },
    )
    wheel = wheelhouse / built.stdout.strip().splitlines()[-1]

    assert wheel.name == f"libresbx-{EXPECTED_VERSION}-py3-none-{EXPECTED_PLATFORM}.whl"
    with zipfile.ZipFile(wheel) as archive:
        wheel_metadata_name = next(
            name for name in archive.namelist() if name.endswith(".dist-info/WHEEL")
        )
        assert f"Tag: py3-none-{EXPECTED_PLATFORM}\n" in archive.read(
            wheel_metadata_name
        ).decode()
