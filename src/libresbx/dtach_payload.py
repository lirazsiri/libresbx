"""Resolve and validate LibreSBX's bundled dtach executable."""

from __future__ import annotations

import hashlib
import os
from importlib.resources import files
from pathlib import Path
import stat
import struct


DTACH_SHA256 = "c5812ff1701524451c04a753c160631a60a89b9f6116200e9ad0e4f58fce5ef3"
_RESOURCE = ("vendor", "dtach", "dtach")


class DtachPayloadError(RuntimeError):
    """The installed dtach payload is missing or invalid."""


def resolve_dtach_payload() -> Path:
    """Return the installed, validated Linux x86-64 dtach executable."""

    resource = files("libresbx").joinpath(*_RESOURCE)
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
            "bundled dtach payload is not a static Linux x86-64 ELF executable"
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
            or machine != 62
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
            "bundled dtach payload is not a static Linux x86-64 ELF executable"
        ) from None
    if hashlib.sha256(payload).hexdigest() != DTACH_SHA256:
        raise DtachPayloadError("bundled dtach payload digest does not match")
    return path
