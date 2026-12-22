"""Fuzz the mapping from guest Git branch reports to host tracking refs."""

import re
import sys

import atheris

with atheris.instrument_imports(include=["libresbx.git_return"]):
    from libresbx.git_return import RemoteTrackingPrefix, SyncLimits, _parse_guest_heads


PREFIX = RemoteTrackingPrefix("sbx")
LIMITS = SyncLimits()


def fuzz(data: bytes) -> None:
    # Frame arbitrary branch bytes so mutations reach the name checks without
    # having to discover the Git wire format and a full object ID first.
    for algorithm, size in (("sha1", 40), ("sha256", 64)):
        record = b"a" * size + b"\0refs/heads/" + data + b"\n"
        for report in (data, record):
            refs = _parse_guest_heads(report, PREFIX, algorithm, LIMITS)
            if not refs:
                continue
            for name, oid in refs.items():
                assert name.startswith(b"refs/remotes/sbx/")
                assert len(name) <= LIMITS.ref_name_bytes
                assert b".." not in name and b"//" not in name
                assert not any(part.startswith(b".") for part in name.split(b"/"))
                assert len(oid) == size and re.fullmatch("[0-9a-f]+", oid)
            # Ambiguous duplicate destinations must invalidate the whole report.
            assert _parse_guest_heads(report * 2, PREFIX, algorithm, LIMITS) is None


if __name__ == "__main__":
    atheris.Setup(sys.argv, fuzz)
    atheris.Fuzz()
