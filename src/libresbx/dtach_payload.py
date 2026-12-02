"""Resolve and validate LibreSBX's bundled dtach executable."""

from __future__ import annotations

import hashlib
import os
import platform
from importlib.resources import files
from pathlib import Path
import stat
import struct


DTACH_SHA256 = "c5812ff1701524451c04a753c160631a60a89b9f6116200e9ad0e4f58fce5ef3"
DTACH_AARCH64_SHA256 = "da62e3d41efc160e91d1b4f378cb3cd85c2a899517cc4f6a04c2fc8c18508e1b"
_RESOURCE = ("vendor", "dtach", "dtach")


class DtachPayloadError(RuntimeError):
    """The installed dtach payload is missing or invalid."""


def resolve_dtach_payload(*, architecture: str | None = None) -> Path:
    """Return the installed static Linux payload for the local guest CPU."""

    architecture = architecture or platform.machine()
    arm = architecture in {"arm64", "aarch64"}
    if not arm and architecture not in {"x86_64", "amd64"}:
        raise DtachPayloadError(f"no bundled dtach payload for {architecture}")
    resource = files("libresbx").joinpath(
        *_RESOURCE[:-1], "dtach-aarch64" if arm else _RESOURCE[-1]
    )
    expected_machine = 183 if arm else 62
    expected_digest = DTACH_AARCH64_SHA256 if arm else DTACH_SHA256
    description = "Linux aarch64" if arm else "Linux x86-64"
    try:
        path = Path(os.fspath(resource))
        metadata = path.lstat()
    except (FileNotFoundError, OSError, TypeError) as error:
        raise DtachPayloadError("bundled dtach payload is unavailable") from error

    if not stat.S_ISREG(metadata.st_mode):
        raise DtachPayloadError("bundled dtach payload is not a regular file")
    if metadata.st_mode & 0o111 == 0:
        raise DtachPayloadError("bundled dtach payload is not executable")

    try:
        payload = path.read_bytes()
    except OSError as error:
        raise DtachPayloadError("bundled dtach payload cannot be read") from error
    # ELF64, little endian, current ELF version, ET_EXEC, EM_X86_64.
    if len(payload) < 64 or payload[:7] != b"\x7fELF\x02\x01\x01":
        raise DtachPayloadError(
            f"bundled dtach payload is not a static {description} ELF executable"
        )
    try:
        (
            elf_type,
            machine,
            version,
            _entry,
            program_offset,
            _section_offset,
            _flags,
            header_size,
            program_entry_size,
            program_count,
            _section_entry_size,
            _section_count,
            _section_names,
        ) = struct.unpack_from("<HHIQQQIHHHHHH", payload, 16)
        program_end = program_offset + program_entry_size * program_count
        if (
            elf_type != 2
            or machine != expected_machine
            or version != 1
            or header_size != 64
            or program_entry_size != 56
            or program_count == 0
            or program_end > len(payload)
        ):
            raise ValueError
        program_types = {
            struct.unpack_from(
                "<I", payload, program_offset + index * program_entry_size
            )[0]
            for index in range(program_count)
        }
        if 2 in program_types or 3 in program_types:  # PT_DYNAMIC, PT_INTERP
            raise ValueError
    except (struct.error, ValueError):
        raise DtachPayloadError(
            f"bundled dtach payload is not a static {description} ELF executable"
        ) from None
    if hashlib.sha256(payload).hexdigest() != expected_digest:
        raise DtachPayloadError("bundled dtach payload digest does not match")
    return path
