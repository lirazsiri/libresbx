"""Validation for the installed, self-contained dtach payload."""

from __future__ import annotations

import hashlib
import os
import platform
import sys
from pathlib import Path
import struct
import subprocess
import tarfile

import pytest

import libresbx.dtach_payload as dtach_payload
from libresbx.dtach_payload import DtachPayloadError


VENDOR = Path(__file__).parents[2] / "src" / "libresbx" / "vendor" / "dtach"
SOURCE_SHA256 = "32e9fd6923c553c443fab4ec9c1f95d83fa47b771e6e1dafb018c567291492f3"
BINARY_SHA256 = "c5812ff1701524451c04a753c160631a60a89b9f6116200e9ad0e4f58fce5ef3"
IMAGE = (
    "docker.io/library/alpine@"
    "sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a"
)
PACKAGES = (
    "gcc=13.2.1_git20240309-r1",
    "musl-dev=1.2.5-r3",
    "binutils=2.42-r1",
    "make=4.4.1-r2",
)


def _select(monkeypatch, path: Path) -> None:
    class Resources:
        def joinpath(self, *_parts):
            return path

    monkeypatch.setattr(dtach_payload, "files", lambda _package: Resources())


def _elf_payload(*, program_type: int = 1) -> bytes:
    identification = b"\x7fELF\x02\x01\x01" + b"\0" * 9
    header = struct.pack(
        "<HHIQQQIHHHHHH",
        2,  # ET_EXEC
        62,  # EM_X86_64
        1,
        0x400000,
        64,
        0,
        0,
        64,
        56,
        1,
        0,
        0,
        0,
    )
    program = struct.pack(
        "<IIQQQQQQ",
        program_type,
        5,
        0,
        0x400000,
        0x400000,
        120,
        120,
        0x1000,
    )
    return identification + header + program


def _write_valid(monkeypatch, path: Path) -> bytearray:
    payload = bytearray(_elf_payload())
    path.write_bytes(payload)
    path.chmod(0o700)
    _select(monkeypatch, path)
    monkeypatch.setattr(
        dtach_payload, "DTACH_SHA256", hashlib.sha256(payload).hexdigest()
    )
    return payload


def _program_types(payload: bytes) -> set[int]:
    program_offset = struct.unpack_from("<Q", payload, 32)[0]
    program_entry_size, program_count = struct.unpack_from("<HH", payload, 54)
    return {
        struct.unpack_from(
            "<I", payload, program_offset + index * program_entry_size
        )[0]
        for index in range(program_count)
    }


def test_resolves_checked_in_static_linux_x86_64_payload():
    path = dtach_payload.resolve_dtach_payload(architecture="x86_64")
    payload = path.read_bytes()
    elf_type, machine = struct.unpack_from("<HH", payload, 16)

    assert path.name == "dtach"
    assert path.stat().st_mode & 0o111
    assert payload[:7] == b"\x7fELF\x02\x01\x01"
    assert elf_type == 2  # ET_EXEC
    assert machine == 62  # EM_X86_64
    assert 2 not in _program_types(payload)  # PT_DYNAMIC
    assert 3 not in _program_types(payload)  # PT_INTERP
    assert hashlib.sha256(payload).hexdigest() == dtach_payload.DTACH_SHA256


@pytest.mark.parametrize("kind", ["missing", "directory", "non_executable"])
def test_rejects_each_unusable_resource_guard(monkeypatch, tmp_path, kind):
    path = tmp_path / "dtach"
    if kind == "directory":
        path.mkdir()
    elif kind == "non_executable":
        _write_valid(monkeypatch, path)
        path.chmod(0o600)
    _select(monkeypatch, path)

    with pytest.raises(DtachPayloadError):
        dtach_payload.resolve_dtach_payload(architecture="x86_64")


def test_rejects_unreadable_resource_guard(monkeypatch, tmp_path):
    path = tmp_path / "dtach"
    _write_valid(monkeypatch, path)
    original_read_bytes = Path.read_bytes

    def unreadable(candidate):
        if candidate == path:
            raise PermissionError("fixture")
        return original_read_bytes(candidate)

    monkeypatch.setattr(Path, "read_bytes", unreadable)
    with pytest.raises(DtachPayloadError, match="cannot be read"):
        dtach_payload.resolve_dtach_payload(architecture="x86_64")


def test_rejects_non_symlink_special_file(monkeypatch, tmp_path):
    path = tmp_path / "dtach"
    os.mkfifo(path)
    _select(monkeypatch, path)

    with pytest.raises(DtachPayloadError, match="regular file"):
        dtach_payload.resolve_dtach_payload(architecture="x86_64")


def test_rejects_symlink_resource(monkeypatch, tmp_path):
    target = tmp_path / "target"
    target.write_bytes(_elf_payload())
    target.chmod(0o700)
    path = tmp_path / "dtach"
    path.symlink_to(target)
    _select(monkeypatch, path)

    with pytest.raises(DtachPayloadError, match="regular file"):
        dtach_payload.resolve_dtach_payload(architecture="x86_64")


@pytest.mark.parametrize(
    ("invalid_class", "offset", "replacement"),
    [
        ("ELF magic", 0, b"NOPE"),
        ("ELF class", 4, b"\x01"),
        ("ELF type", 16, struct.pack("<H", 3)),
        ("machine", 18, struct.pack("<H", 40)),
        ("program table bounds", 32, struct.pack("<Q", 4096)),
        ("ELF header size", 52, struct.pack("<H", 63)),
        ("program header size", 54, struct.pack("<H", 55)),
        ("program header count", 56, struct.pack("<H", 0)),
        ("PT_DYNAMIC", 64, struct.pack("<I", 2)),
        ("PT_INTERP", 64, struct.pack("<I", 3)),
    ],
)
def test_rejects_each_elf_guard_before_digest(
    monkeypatch, tmp_path, invalid_class, offset, replacement
):
    path = tmp_path / "dtach"
    payload = _write_valid(monkeypatch, path)
    payload[offset : offset + len(replacement)] = replacement
    path.write_bytes(payload)
    monkeypatch.setattr(
        dtach_payload, "DTACH_SHA256", hashlib.sha256(payload).hexdigest()
    )

    with pytest.raises(DtachPayloadError, match="static Linux x86-64"):
        dtach_payload.resolve_dtach_payload(architecture="x86_64")


def test_rejects_digest_mismatch_for_otherwise_valid_payload(monkeypatch, tmp_path):
    path = tmp_path / "dtach"
    _write_valid(monkeypatch, path)
    monkeypatch.setattr(dtach_payload, "DTACH_SHA256", "0" * 64)

    with pytest.raises(DtachPayloadError, match="digest"):
        dtach_payload.resolve_dtach_payload(architecture="x86_64")


@pytest.mark.skipif(sys.platform != "linux" or platform.machine() not in {"x86_64", "amd64"}, reason="executes the Linux x86-64 guest payload on the host")
def test_payload_version_help_and_required_option_surface():
    payload = VENDOR / "dtach"
    version = subprocess.run(
        [payload, "--version"], check=True, capture_output=True, text=True
    )
    help_result = subprocess.run(
        [payload, "--help"], check=True, capture_output=True, text=True
    )

    assert version.stdout == "dtach - version 0.9, compiled on Jan  1 1970 at 00:00:00.\n"
    for surface in ("-N", "-c", "-a", "-p", "-E", "-z", "-r <method>", "winch"):
        assert surface in help_result.stdout

    invalid_socket = "/tmp/" + "x" * 120
    commands = (
        ([payload, "-N", invalid_socket, "/bin/true"], "Filename too long"),
        (
            [payload, "-c", invalid_socket, "-E", "-z", "-r", "winch", "/bin/true"],
            "Attaching to a session requires a terminal.",
        ),
        (
            [payload, "-a", invalid_socket, "-E", "-z", "-r", "winch"],
            "Attaching to a session requires a terminal.",
        ),
        ([payload, "-p", invalid_socket], "Filename too long"),
    )
    for command, expected_failure in commands:
        result = subprocess.run(
            command, input="", capture_output=True, text=True, timeout=2
        )
        assert result.returncode != 0
        combined_output = result.stdout + result.stderr
        assert expected_failure in combined_output
        assert "Invalid mode" not in combined_output
        assert "Invalid option" not in combined_output


def test_source_binary_toolchain_and_license_provenance_are_consistent():
    source = VENDOR / "dtach-0.9.tar.gz"
    binary = VENDOR / "dtach"
    readme = (VENDOR / "README.md").read_text()
    rebuild = (VENDOR / "rebuild.sh").read_text()

    assert hashlib.sha256(source.read_bytes()).hexdigest() == SOURCE_SHA256
    assert hashlib.sha256(binary.read_bytes()).hexdigest() == BINARY_SHA256
    with tarfile.open(source) as archive:
        configure = archive.extractfile("dtach-0.9/configure.ac")
        copying = archive.extractfile("dtach-0.9/COPYING")
        assert configure is not None
        assert copying is not None
        assert b"AC_INIT(dtach, 0.9," in configure.read()
        assert copying.read() == (VENDOR / "COPYING").read_bytes()

    for value in (SOURCE_SHA256, BINARY_SHA256, IMAGE, *PACKAGES):
        assert value in readme
        assert value in rebuild
    for flag in (
        '--platform linux/amd64',
        'CFLAGS="-I. -Os -static -fno-ident"',
        'LDFLAGS="-static -Wl,--build-id=none"',
        "SOURCE_DATE_EPOCH=0",
        "strip -R .comment -R .note.gnu.build-id",
    ):
        assert flag in rebuild
    assert hashlib.sha256((VENDOR / "MUSL-COPYRIGHT").read_bytes()).hexdigest() == (
        "f9bc4423732350eb0b3f7ed7e91d530298476f8fec0c6c427a1c04ade22655af"
    )
    assert (
        "f9bc4423732350eb0b3f7ed7e91d530298476f8fec0c6c427a1c04ade22655af"
        in readme
    )
    assert hashlib.sha256(
        (VENDOR / "GCC-COPYING.RUNTIME").read_bytes()
    ).hexdigest() == (
        "9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74"
    )
    assert (
        "9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74"
        in readme
    )


def test_resolves_checked_in_static_linux_aarch64_payload():
    path = dtach_payload.resolve_dtach_payload(architecture="aarch64")
    payload = path.read_bytes()
    assert path.name == "dtach-aarch64"
    assert struct.unpack_from("<HH", payload, 16) == (2, 183)
    assert not {2, 3} & _program_types(payload)
    assert hashlib.sha256(payload).hexdigest() == dtach_payload.DTACH_AARCH64_SHA256
