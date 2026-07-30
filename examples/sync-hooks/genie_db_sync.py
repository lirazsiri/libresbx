#!/usr/bin/env python3
"""Reconcile a project's host and sandbox Genie databases."""

from __future__ import annotations

import hashlib
import os
import secrets
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Iterator, Mapping


SUPPORTED_REASONS = frozenset(
    {"sync", "post-run", "post-exec", "pre-stop", "pre-remove"}
)
MAX_DATABASE_BYTES = 256 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
PathArgument = str | os.PathLike[str]


class HookError(RuntimeError):
    """A failure that can be reported without a Python traceback."""


class GenieDatabaseSync:
    """Own one complete host/guest Genie database reconciliation."""

    class _Guest:
        """Keep every operation crossing into the guest in one place."""

        def __init__(self, execute: str) -> None:
            self._execute = execute

        def _argv(self, *arguments: PathArgument) -> tuple[str, ...]:
            return (
                self._execute,
                *(os.fspath(argument) for argument in arguments),
            )

        def _run(
            self, *arguments: PathArgument, stdin: BinaryIO | None = None
        ) -> None:
            subprocess.run(
                self._argv(*arguments),
                check=True,
                stdin=stdin,
            )

        def _genie_sync(
            self, *arguments: PathArgument, purpose: str
        ) -> None:
            command = self._argv(
                "genie",
                "--no-interactive",
                "db",
                "sync",
                *arguments,
            )
            result = subprocess.run(
                command,
                check=False,
                stdout=subprocess.DEVNULL,
            )
            if result.returncode != 0:
                raise HookError(
                    f"{purpose} failed (Genie exit {result.returncode})"
                )

        def file_exists(self, path: PurePosixPath) -> bool:
            result = subprocess.run(
                self._argv("test", "-f", path),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if result.returncode not in (0, 1):
                raise HookError(f"guest file probe exited {result.returncode}")
            return result.returncode == 0

        def export_database(
            self, source: PurePosixPath, destination: PurePosixPath
        ) -> None:
            """Create a WAL-safe logical copy inside the guest."""

            self._genie_sync(
                "--source",
                source,
                "--destination",
                destination,
                "--keep-snapshots",
                "0",
                purpose="guest database export",
            )

        def copy_from(
            self, source: PurePosixPath, destination: Path
        ) -> None:
            """Copy a bounded guest file into a new host file."""

            process = subprocess.Popen(
                self._argv("cat", "--", source),
                stdout=subprocess.PIPE,
            )
            assert process.stdout is not None
            size = 0
            try:
                with destination.open("xb") as output:
                    while chunk := process.stdout.read(CHUNK_BYTES):
                        size += len(chunk)
                        if size > MAX_DATABASE_BYTES:
                            raise HookError(
                                "guest database is larger than 256 MiB"
                            )
                        output.write(chunk)
                if process.wait() != 0:
                    raise HookError("guest database copy failed")
                destination.chmod(0o600)
            except BaseException:
                process.kill()
                process.wait()
                destination.unlink(missing_ok=True)
                raise
            finally:
                process.stdout.close()

        def apply_database(
            self,
            image: Path,
            destination: PurePosixPath,
            scratch: PurePosixPath,
        ) -> None:
            incoming = scratch / "incoming.sqlite"
            with image.open("rb") as input_file:
                self._run(
                    "sh",
                    "-c",
                    'umask 077; cat >"$1"',
                    "copy-to-guest",
                    incoming,
                    stdin=input_file,
                )
            self._run("mkdir", "-p", "--", destination.parent)
            self._genie_sync(
                "--source",
                incoming,
                "--destination",
                destination,
                "--snapshot-root",
                scratch / "snapshots",
                "--keep-snapshots",
                "0",
                purpose="guest database apply",
            )

        @contextmanager
        def scratch_directory(self) -> Iterator[PurePosixPath]:
            path = PurePosixPath(
                f"/tmp/libresbx-genie-db-sync-{secrets.token_hex(16)}"
            )
            self._run("mkdir", "-m", "700", "--", path)
            body_failed = False
            try:
                yield path
            except BaseException:
                body_failed = True
                raise
            finally:
                try:
                    self._run("rm", "-rf", "--", path)
                except subprocess.CalledProcessError:
                    if not body_failed:
                        raise
                    print(
                        f"genie-db-sync: could not remove {path}",
                        file=sys.stderr,
                    )

    def __init__(self, environment: Mapping[str, str]) -> None:
        self._environment = environment
        self._host_project = Path(
            environment["LIBRESBX_SYNC_HOST_PROJECT"]
        ).resolve(strict=True)
        self._guest_root = PurePosixPath(
            environment["LIBRESBX_SYNC_GUEST_ROOT"]
        )
        self._temporary = Path(
            environment["LIBRESBX_SYNC_TMPDIR"]
        ).resolve(strict=True)
        self._guest = self._Guest(environment["LIBRESBX_GUEST_EXEC"])

    def _host_genie_sync(
        self, *arguments: PathArgument, purpose: str
    ) -> None:
        command = (
            "genie",
            "--no-interactive",
            "db",
            "sync",
            *(os.fspath(argument) for argument in arguments),
        )
        result = subprocess.run(
            command,
            check=False,
            stdout=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            raise HookError(
                f"{purpose} failed (Genie exit {result.returncode})"
            )

    def _export_host_database(
        self, source: Path, destination: Path
    ) -> None:
        """Use Genie's missing-destination mode as a WAL-safe logical copy."""

        self._host_genie_sync(
            "--source",
            source,
            "--destination",
            destination,
            "--keep-snapshots",
            "0",
            purpose="host database export",
        )

    def _state_directory(self) -> Path:
        configured = self._environment.get("XDG_STATE_HOME")
        if configured and not os.path.isabs(configured):
            raise HookError("XDG_STATE_HOME must be absolute")
        state_home = (
            Path(configured)
            if configured
            else Path.home() / ".local" / "state"
        )
        project_id = hashlib.sha256(
            b"libresbx-genie-db-sync-v1\0"
            + os.fsencode(self._host_project)
        ).hexdigest()
        state = state_home / "libresbx" / "genie-db-sync" / project_id
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        state.chmod(0o700)
        return state

    def _download_guest_database(
        self,
        guest_database: PurePosixPath,
        mirror: Path,
        scratch: PurePosixPath,
    ) -> None:
        guest_export = scratch / "export.sqlite"
        self._guest.export_database(guest_database, guest_export)
        staging = mirror.with_name(
            f"{mirror.name}.new-{secrets.token_hex(8)}"
        )
        try:
            self._guest.copy_from(guest_export, staging)
            os.replace(staging, mirror)
        finally:
            staging.unlink(missing_ok=True)

    def synchronize(self) -> str:
        """Reconcile both databases and return a short result description."""

        host_directory = self._host_project / ".genie"
        if not host_directory.is_dir():
            return "nothing to sync"

        host_database = host_directory / "genie.db"
        guest_database = self._guest_root / ".genie" / "genie.db"
        host_exists = host_database.is_file()
        guest_exists = self._guest.file_exists(guest_database)
        if not host_exists and not guest_exists:
            return "nothing to sync"

        state = self._state_directory()
        # A stable mirror gives Genie's snapshots a stable pair identity.
        mirror = state / "guest.sqlite"

        with self._guest.scratch_directory() as scratch:
            if host_exists and not guest_exists:
                image = self._temporary / "host.sqlite"
                self._export_host_database(host_database, image)
                self._guest.apply_database(
                    image,
                    guest_database,
                    scratch,
                )
                return "copied host database to guest"

            self._download_guest_database(
                guest_database,
                mirror,
                scratch,
            )

            if not host_exists:
                self._export_host_database(mirror, host_database)
                return "copied guest database to host"

            self._host_genie_sync(
                host_database,
                mirror,
                "--snapshot-root",
                state / "snapshots",
                purpose="database reconciliation",
            )
            image = self._temporary / "reconciled.sqlite"
            self._export_host_database(mirror, image)
            self._guest.apply_database(
                image,
                guest_database,
                scratch,
            )
            return "reconciled host and guest databases"


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in SUPPORTED_REASONS:
        print(f"usage: {Path(sys.argv[0]).name} REASON", file=sys.stderr)
        return 64
    try:
        result = GenieDatabaseSync(os.environ).synchronize()
    except KeyError as error:
        print(f"genie-db-sync: missing {error.args[0]}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(
            f"genie-db-sync: command exited {error.returncode}",
            file=sys.stderr,
        )
        return 1
    except (OSError, HookError) as error:
        print(f"genie-db-sync: {error}", file=sys.stderr)
        return 1
    print(f"genie-db-sync: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
