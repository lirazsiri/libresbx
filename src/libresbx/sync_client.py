"""Small Python conveniences over ``LIBRESBX_GUEST_EXEC`` process stdio."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


GUEST_EXEC_ENVIRONMENT = "LIBRESBX_GUEST_EXEC"
_BYPASS_KEYWORDS = frozenset({"executable", "shell"})


def popen(
    argv: Sequence[str | os.PathLike[str]],
    **kwargs: Any,
) -> subprocess.Popen[Any]:
    """Spawn guest argv with caller-selected streaming/full-duplex stdio."""

    _reject_bypass_keywords(kwargs)
    arguments = _arguments(argv)
    environment = kwargs.get("env")
    executable = _guest_exec(environment)
    return subprocess.Popen((executable, *arguments), **kwargs)


def run(
    argv: Sequence[str | os.PathLike[str]],
    **kwargs: Any,
) -> subprocess.CompletedProcess[Any]:
    """Run guest argv to completion and raise on a nonzero guest status."""

    _reject_bypass_keywords(kwargs)
    if "check" in kwargs:
        raise TypeError("sync_client.run is always checked")
    arguments = _arguments(argv)
    environment = kwargs.get("env")
    executable = _guest_exec(environment)
    return subprocess.run((executable, *arguments), check=True, **kwargs)


def copy_from(
    guest_path: str | os.PathLike[str],
    host_path: str | os.PathLike[str],
    *,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Copy one guest file to a host file through ordinary process stdout."""

    with Path(host_path).open("wb") as destination:
        return run(
            ("cat", "--", os.fspath(guest_path)),
            stdout=destination,
            env=env,
        )


def copy_to(
    host_path: str | os.PathLike[str],
    guest_path: str | os.PathLike[str],
    *,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Copy one host file to a guest file through ordinary process stdin."""

    with Path(host_path).open("rb") as source:
        return run(
            ("tee", "--", os.fspath(guest_path)),
            stdin=source,
            stdout=subprocess.DEVNULL,
            env=env,
        )


def _arguments(
    argv: Sequence[str | os.PathLike[str]],
) -> tuple[str, ...]:
    if isinstance(argv, (str, bytes)):
        raise TypeError("guest argv must be a sequence, not str or bytes")
    arguments = tuple(os.fspath(argument) for argument in argv)
    if not arguments:
        raise ValueError("guest command must not be empty")
    if any("\x00" in argument for argument in arguments):
        raise ValueError("guest command arguments must not contain null bytes")
    return arguments


def _reject_bypass_keywords(kwargs: Mapping[str, object]) -> None:
    bypass = _BYPASS_KEYWORDS.intersection(kwargs)
    if bypass:
        keyword = sorted(bypass)[0]
        raise TypeError(f"sync_client does not accept {keyword}=")


def _guest_exec(environment: object) -> str:
    values = os.environ if environment is None else environment
    if not isinstance(values, Mapping):
        raise TypeError("env must be a mapping")
    executable = values.get(GUEST_EXEC_ENVIRONMENT)
    if not isinstance(executable, str) or not executable:
        raise RuntimeError(f"{GUEST_EXEC_ENVIRONMENT} is not set")
    if not os.path.isabs(executable):
        raise RuntimeError(f"{GUEST_EXEC_ENVIRONMENT} must be absolute")
    return executable
