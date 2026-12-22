#!/usr/bin/env python3
"""Reconcile a project's host and sandbox Genie databases."""

from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import secrets
import selectors
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable, Iterator, Mapping


SUPPORTED_REASONS = frozenset(
    {"sync", "post-run", "post-exec", "pre-stop", "pre-remove"}
)
MAX_DATABASE_BYTES = 256 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
BUSY_TIMEOUT_MS = 5000
GUEST_READ_TIMEOUT = 120
PathArgument = str | os.PathLike[str]


class HookError(RuntimeError):
    """A failure that can be reported without a Python traceback."""


class GenieDatabaseSync:
    """Own one complete host/guest Genie database reconciliation."""

    class _Guest:
        """Keep every operation crossing into the guest in one place."""

        def __init__(
            self,
            execute: str,
            host_genie: Callable[[], Path],
            guest_root: PurePosixPath,
        ) -> None:
            self._execute = execute
            self._host_genie = host_genie
            self._guest_root = guest_root
            self._genie: str | None = None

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

        def _supports_database_sync(self, executable: PathArgument) -> bool:
            probe = (
                'help=$("$1" --no-interactive db sync --help 2>/dev/null) && '
                "printf '%s\\n' \"$help\" "
                "| grep -q '^Usage: genie db sync ' && "
                "printf '%s\\n' \"$help\" "
                "| grep -q -- '--busy-timeout-ms'"
            )
            result = subprocess.run(
                self._argv(
                    "sh",
                    "-c",
                    probe,
                    "probe-guest-genie",
                    executable,
                ),
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return result.returncode == 0

        def _cached_host_genie(self) -> str:
            source = self._host_genie()
            with source.open("rb") as input_file:
                size = os.fstat(input_file.fileno()).st_size
                if size > MAX_DATABASE_BYTES:
                    raise HookError(
                        "host Genie executable is larger than 256 MiB"
                    )
                digest_builder = hashlib.sha256()
                while chunk := input_file.read(CHUNK_BYTES):
                    digest_builder.update(chunk)
                digest = digest_builder.hexdigest()
                input_file.seek(0)

                directory = (
                    self._guest_root.parent
                    / ".libresbx-cache"
                    / "genie-db-sync"
                    / digest
                )
                executable = directory / "genie"
                verify = (
                    'test -f "$1" && test -x "$1" && '
                    'test "$(sha256sum -- "$1" | cut -d " " -f 1)" = "$2"'
                )
                cached = subprocess.run(
                    self._argv(
                        "sh",
                        "-c",
                        verify,
                        "verify-cached-genie",
                        executable,
                        digest,
                    ),
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if cached.returncode != 0:
                    staging = directory / (
                        f".genie.new-{secrets.token_hex(16)}"
                    )
                    install = (
                        "set -eu; umask 077; "
                        'mkdir -p -- "$1"; chmod 700 "$1"; '
                        'trap \'rm -f -- "$2"\' EXIT; '
                        'cat >"$2"; chmod 700 "$2"; '
                        'test "$(sha256sum -- "$2" | cut -d " " -f 1)" = "$4"; '
                        'mv -f -- "$2" "$3"'
                    )
                    self._run(
                        "sh",
                        "-c",
                        install,
                        "cache-host-genie",
                        directory,
                        staging,
                        executable,
                        digest,
                        stdin=input_file,
                    )

            if not self._supports_database_sync(executable):
                raise HookError(
                    "cached host Genie cannot run database sync in the guest"
                )
            normalized = subprocess.run(
                self._argv(
                    "sh",
                    "-c",
                    'cd -- "$1" && exec "$2" --no-interactive board',
                    "normalize-guest-genie-database",
                    self._guest_root,
                    executable,
                ),
                check=False,
                stdout=subprocess.DEVNULL,
            )
            if normalized.returncode != 0:
                raise HookError(
                    "cached host Genie could not normalize the guest database"
                )
            return os.fspath(executable)

        def _genie_executable(self) -> str:
            if self._genie is None:
                self._genie = self._cached_host_genie()
            return self._genie

        @staticmethod
        def _read_guest(
            command: tuple[str, ...], output: BinaryIO, limit: int, purpose: str
        ) -> int:
            """Bound bytes and time even when the guest stalls or ignores its limits."""

            deadline = time.monotonic() + GUEST_READ_TIMEOUT
            with subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
            ) as process:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(process.stdout, selectors.EVENT_READ)
                        remaining = limit
                        while True:
                            timeout = deadline - time.monotonic()
                            if timeout <= 0 or not selector.select(timeout):
                                raise HookError(f"{purpose} timed out")
                            chunk = os.read(
                                process.stdout.fileno(), min(CHUNK_BYTES, remaining + 1)
                            )
                            if not chunk:
                                break
                            remaining -= len(chunk)
                            if remaining < 0:
                                raise HookError(f"{purpose} exceeds {limit} bytes")
                            output.write(chunk)
                    return process.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired as error:
                    process.kill()
                    raise HookError(f"{purpose} timed out") from error
                except BaseException:
                    process.kill()
                    raise

        def _genie_sync(
            self, *arguments: PathArgument, purpose: str
        ) -> None:
            command = self._argv(
                self._genie_executable(),
                "--no-interactive",
                "db",
                "sync",
                "--busy-timeout-ms",
                str(BUSY_TIMEOUT_MS),
                *arguments,
            )
            output = io.BytesIO()
            status = self._read_guest(command, output, 65536, purpose)
            if status != 0:
                message = output.getvalue().decode(errors="replace")
                diagnostic = " ".join(message.split())[:2000]
                detail = f": {diagnostic}" if diagnostic else ""
                raise HookError(f"{purpose} failed (Genie exit {status}){detail}")

        def database_fingerprint(self, path: PurePosixPath) -> str:
            script = (
                'set -eu; for suffix in "" "-wal"; do '
                'candidate="$1$suffix"; '
                'test ! -L "$candidate" || exit 65; '
                'if [ -e "$candidate" ]; then '
                'test -f "$candidate" || exit 65; '
                'size=$(wc -c < "$candidate"); '
                'test "$size" -le "$2" || exit 65; '
                'digest=$(sha256sum -- "$candidate"); '
                'printf "%s\\n" "${digest%% *}"; '
                'else printf "missing\\n"; fi; done'
            )
            output = io.BytesIO()
            returncode = self._read_guest(
                self._argv(
                    "sh",
                    "-c",
                    script,
                    "fingerprint-guest-genie-database",
                    path,
                    str(MAX_DATABASE_BYTES),
                ),
                output,
                1024,
                "guest database fingerprint",
            )
            if returncode == 65:
                raise HookError(
                    "guest database and WAL must be regular files up to 256 MiB"
                )
            if returncode != 0:
                raise HookError(
                    f"guest database fingerprint exited {returncode}"
                )
            try:
                values = output.getvalue().decode("ascii").splitlines()
            except UnicodeDecodeError as error:
                raise HookError("guest database fingerprint is not ASCII") from error
            if len(values) != 2 or any(
                value != "missing"
                and (
                    len(value) != 64
                    or any(character not in "0123456789abcdef" for character in value)
                )
                for value in values
            ):
                raise HookError("guest database fingerprint is invalid")
            return ":".join(values)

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

            with destination.open("xb") as output:
                try:
                    os.fchmod(output.fileno(), 0o600)
                    if self._read_guest(
                        self._argv("cat", "--", source),
                        output,
                        MAX_DATABASE_BYTES,
                        "guest database copy",
                    ) != 0:
                        raise HookError("guest database copy failed")
                    output.flush()
                except BaseException:
                    destination.unlink(missing_ok=True)
                    raise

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
        self._host_genie: Path | None = None
        self._guest = self._Guest(
            environment["LIBRESBX_GUEST_EXEC"],
            self._host_genie_executable,
            self._guest_root,
        )

    def _host_genie_executable(self) -> Path:
        if self._host_genie is not None:
            return self._host_genie
        discovered = shutil.which("genie")
        if discovered is None:
            raise HookError("host Genie executable was not found")
        executable = Path(discovered).resolve(strict=True)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise HookError("host Genie executable is not an executable file")
        support = subprocess.run(
            (
                executable,
                "--no-interactive",
                "db",
                "sync",
                "--help",
            ),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        if (
            support.returncode != 0
            or not support.stdout.startswith("Usage: genie db sync ")
            or "--busy-timeout-ms" not in support.stdout
        ):
            raise HookError("host Genie does not support database sync")
        self._host_genie = executable
        return executable

    def _host_genie_sync(
        self, *arguments: PathArgument, purpose: str
    ) -> None:
        command = (
            self._host_genie_executable(),
            "--no-interactive",
            "db",
            "sync",
            "--busy-timeout-ms",
            str(BUSY_TIMEOUT_MS),
            *(os.fspath(argument) for argument in arguments),
        )
        result = subprocess.run(
            command,
            check=False,
            stdout=subprocess.PIPE,
            text=True,
        )
        if result.returncode != 0:
            diagnostic = " ".join(result.stdout.split())[:2000]
            detail = f": {diagnostic}" if diagnostic else ""
            raise HookError(
                f"{purpose} failed (Genie exit {result.returncode}){detail}"
            )

    def _normalize_host_database(self) -> None:
        normalized = subprocess.run(
            (
                self._host_genie_executable(),
                "--no-interactive",
                "board",
            ),
            cwd=self._host_project,
            check=False,
            stdout=subprocess.DEVNULL,
        )
        if normalized.returncode != 0:
            raise HookError("host Genie could not normalize the host database")

    @staticmethod
    def _database_schema(path: Path) -> tuple[object, ...] | None:
        try:
            database_uri = f"{path.resolve(strict=True).as_uri()}?mode=ro"
            with sqlite3.connect(database_uri, uri=True) as database:
                database.execute("PRAGMA query_only = ON")
                database.execute("PRAGMA trusted_schema = OFF")
                return (
                    database.execute("PRAGMA user_version").fetchone(),
                    tuple(
                        database.execute(
                            "SELECT type, name, tbl_name, sql "
                            "FROM sqlite_schema ORDER BY type, name, tbl_name"
                        )
                    ),
                )
        except (OSError, sqlite3.Error):
            return None

    @classmethod
    def _database_schemas_match(cls, left: Path, right: Path) -> bool:
        left_schema = cls._database_schema(left)
        return left_schema is not None and left_schema == cls._database_schema(right)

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

    @staticmethod
    def _database_fingerprint(path: Path) -> str:
        values = []
        for candidate in (path, path.with_name(f"{path.name}-wal")):
            if not candidate.is_file():
                values.append("missing")
                continue
            digest = hashlib.sha256()
            with candidate.open("rb") as stream:
                while chunk := stream.read(CHUNK_BYTES):
                    digest.update(chunk)
            values.append(digest.hexdigest())
        return ":".join(values)

    @staticmethod
    def _load_fingerprints(state: Path) -> tuple[str, str] | None:
        try:
            document = json.loads((state / "fingerprints.json").read_text())
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return None
        if not isinstance(document, dict):
            return None
        host = document.get("host")
        guest = document.get("guest")
        if not isinstance(host, str) or not isinstance(guest, str):
            return None
        return host, guest

    @staticmethod
    def _store_fingerprints(
        state: Path, host: str, guest: str
    ) -> None:
        destination = state / "fingerprints.json"
        staging = state / f".fingerprints.new-{secrets.token_hex(8)}"
        try:
            staging.write_text(json.dumps({"host": host, "guest": guest}) + "\n")
            staging.chmod(0o600)
            os.replace(staging, destination)
        finally:
            staging.unlink(missing_ok=True)

    def _record_fingerprints(
        self, state: Path, host_database: Path, guest_database: PurePosixPath
    ) -> None:
        self._store_fingerprints(
            state,
            self._database_fingerprint(host_database),
            self._guest.database_fingerprint(guest_database),
        )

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

        # Every sandbox for a project shares the mirror and its snapshots.
        # Keep the entire exchange exclusive, including the fingerprint check
        # and guest upload, so another sandbox cannot replace the mirror midway.
        state = self._state_directory()
        with (state / "sync.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._synchronize_locked(state)

    def _synchronize_locked(self, state: Path) -> str:
        host_directory = self._host_project / ".genie"

        host_database = host_directory / "genie.db"
        guest_database = self._guest_root / ".genie" / "genie.db"
        host_exists = host_database.is_file()
        guest_fingerprint = self._guest.database_fingerprint(guest_database)
        guest_exists = not guest_fingerprint.startswith("missing:")
        if not host_exists and not guest_exists:
            return "nothing to sync"

        # A stable mirror gives Genie's snapshots a stable pair identity.
        mirror = state / "guest.sqlite"

        if host_exists and guest_exists:
            current = (
                self._database_fingerprint(host_database),
                guest_fingerprint,
            )
            if self._load_fingerprints(state) == current:
                return "already synchronized"

        with self._guest.scratch_directory() as scratch:
            if host_exists and not guest_exists:
                self._normalize_host_database()
                image = self._temporary / "host.sqlite"
                self._export_host_database(host_database, image)
                self._guest.apply_database(
                    image,
                    guest_database,
                    scratch,
                )
                self._record_fingerprints(
                    state, host_database, guest_database
                )
                return "copied host database to guest"

            self._download_guest_database(
                guest_database,
                mirror,
                scratch,
            )

            if not host_exists:
                self._export_host_database(mirror, host_database)
                self._record_fingerprints(
                    state, host_database, guest_database
                )
                return "copied guest database to host"

            if not self._database_schemas_match(host_database, mirror):
                self._normalize_host_database()

            self._host_genie_sync(
                host_database,
                mirror,
                "--snapshot-root",
                state / "snapshots",
                purpose="bidirectional database reconciliation",
            )
            image = self._temporary / "reconciled.sqlite"
            self._export_host_database(mirror, image)
            self._guest.apply_database(
                image,
                guest_database,
                scratch,
            )
            self._record_fingerprints(state, host_database, guest_database)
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
