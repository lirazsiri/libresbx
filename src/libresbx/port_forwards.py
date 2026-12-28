"""Persistent host-side TCP forwarding for LibreSBX sandboxes."""

from __future__ import annotations

import argparse
import errno
import hashlib
import ipaddress
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

if os.name != "nt":
    import fcntl
else:
    import psutil
    from . import windows_host as fcntl
    from .windows_host import pipe_ready, private_directory

from .errors import InfrastructureFailure, OutputStream
from .sessions import (
    SandboxResolutionError,
    SandboxResolutionReason,
    SessionContractError,
    sanitize_session_display,
)


_SAFE_SANDBOX_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,254}\Z")
_IDENTITY = re.compile(r"\A[0-9a-f]{64}\Z")
_CREATION = re.compile(r"\A[0-9a-f]{32}\Z")
_MANAGED_LABEL = "sbx.managed"
_IDENTITY_LABEL = "sbx.identity"
_CREATION_LABEL = "sbx.creation"
_HOST_CWD_LABEL = "sbx.host-cwd"
_STATE_SCHEMA = 1
_STARTUP_TIMEOUT_SECONDS = 5.0
_APPLY_TIMEOUT_SECONDS = 10.0
_LEASE_WAIT_SECONDS = 5.0
_FORCE_STOP_TIMEOUT_SECONDS = 2.0
_PROCESS_POLL_SECONDS = 0.05
_DIAGNOSTIC_LIMIT = 1024
_PROVIDER_RUNNING_STATUS = "Running"
_PROVIDER_STOPPED_STATUSES = frozenset(("Stopped", "Crashed"))


class PortForwardError(ValueError):
    """A port request or retained forwarding document is invalid."""


class PortProtocol(str, Enum):
    TCP = "tcp"
    TCP4 = "tcp4"
    TCP6 = "tcp6"


class ForwardState(str, Enum):
    ACTIVE = "active"
    RECONNECTING = "reconnecting"
    WAITING = "waiting"
    CONFLICT = "conflict"


@dataclass(frozen=True, order=True)
class Listener:
    address: str
    port: int

    def __post_init__(self) -> None:
        try:
            parsed = ipaddress.ip_address(self.address)
        except ValueError as error:
            raise PortForwardError(f"invalid listener address {self.address!r}") from error
        if parsed.compressed != self.address:
            object.__setattr__(self, "address", parsed.compressed)
        _validate_port(self.port, field="host port")

    @property
    def family(self) -> int:
        return socket.AF_INET6 if ":" in self.address else socket.AF_INET

    def display(self) -> str:
        address = f"[{self.address}]" if self.family == socket.AF_INET6 else self.address
        return f"{address}:{self.port}"

    def document(self) -> dict[str, object]:
        return {"address": self.address, "port": self.port}


@dataclass(frozen=True)
class PortSpec:
    host_address: str | None
    host_port: int | None
    sandbox_port: int
    protocol: PortProtocol
    protocol_explicit: bool = False


@dataclass(frozen=True)
class PortMapping:
    listeners: tuple[Listener, ...]
    sandbox_port: int
    protocol: PortProtocol
    explicit_host: bool = False

    def __post_init__(self) -> None:
        if not self.listeners:
            raise PortForwardError("a mapping requires at least one host listener")
        _validate_port(self.sandbox_port, field="sandbox port")
        ports = {listener.port for listener in self.listeners}
        if len(ports) != 1:
            raise PortForwardError("all listeners in a logical mapping need one host port")
        if len(set(self.listeners)) != len(self.listeners):
            raise PortForwardError("a mapping contains a duplicate listener")
        families = {listener.family for listener in self.listeners}
        if self.protocol is PortProtocol.TCP4 and families != {socket.AF_INET}:
            raise PortForwardError("tcp4 requires IPv4 listeners")
        if self.protocol is PortProtocol.TCP6 and families != {socket.AF_INET6}:
            raise PortForwardError("tcp6 requires IPv6 listeners")

    @property
    def host_port(self) -> int:
        return self.listeners[0].port

    def canonical(self) -> str:
        suffix = f"/{self.protocol.value}"
        if self.explicit_host or len(self.listeners) == 1 and (
            self.listeners[0].address not in {"127.0.0.1", "::1"}
        ):
            listener = self.listeners[0]
            address = (
                f"[{listener.address}]"
                if listener.family == socket.AF_INET6
                else listener.address
            )
            return f"{address}:{self.host_port}:{self.sandbox_port}{suffix}"
        return f"{self.host_port}:{self.sandbox_port}{suffix}"

    def document(self) -> dict[str, object]:
        return {
            "listeners": [listener.document() for listener in self.listeners],
            "sandbox_port": self.sandbox_port,
            "protocol": self.protocol.value,
            "explicit_host": self.explicit_host,
        }

    def listing_document(self, state: ForwardState | None) -> dict[str, object]:
        return {
            "host_port": self.host_port,
            "sandbox_port": self.sandbox_port,
            "protocol": self.protocol.value,
            "listeners": [listener.document() for listener in self.listeners],
            "state": (
                state.value
                if state is not None
                else ForwardState.RECONNECTING.value
            ),
        }

    @classmethod
    def from_document(cls, document: object) -> "PortMapping":
        if not isinstance(document, dict):
            raise PortForwardError("mapping document must be an object")
        raw_listeners = document.get("listeners")
        if not isinstance(raw_listeners, list):
            raise PortForwardError("mapping listeners must be an array")
        listeners = []
        for item in raw_listeners:
            if not isinstance(item, dict):
                raise PortForwardError("listener document must be an object")
            address = item.get("address")
            port = item.get("port")
            if not isinstance(address, str) or not _plain_int(port):
                raise PortForwardError("listener document has invalid fields")
            listeners.append(Listener(address, port))
        protocol_value = document.get("protocol")
        try:
            protocol = PortProtocol(protocol_value)
        except (TypeError, ValueError) as error:
            raise PortForwardError("mapping protocol is invalid") from error
        sandbox_port = document.get("sandbox_port")
        explicit_host = document.get("explicit_host", False)
        if not _plain_int(sandbox_port) or not isinstance(explicit_host, bool):
            raise PortForwardError("mapping document has invalid fields")
        return cls(tuple(listeners), sandbox_port, protocol, explicit_host)


@dataclass(frozen=True)
class PortOwner:
    msb_home: str
    sandbox: str
    identity: str
    creation: str

    def __post_init__(self) -> None:
        if not os.path.isabs(self.msb_home):
            raise PortForwardError("effective MSB_HOME must be absolute")
        if _SAFE_SANDBOX_NAME.fullmatch(self.sandbox) is None:
            raise PortForwardError("sandbox name is invalid")
        if _IDENTITY.fullmatch(self.identity) is None:
            raise PortForwardError("managed sandbox has an invalid sbx.identity label")
        if _CREATION.fullmatch(self.creation) is None:
            raise PortForwardError("managed sandbox has an invalid sbx.creation label")

    @property
    def digest(self) -> str:
        return _digest(
            {
                "msb_home": self.msb_home,
                "sandbox": self.sandbox,
                "identity": self.identity,
                "creation": self.creation,
            }
        )

    @property
    def provider_digest(self) -> str:
        return _digest({"msb_home": self.msb_home})

    def document(self) -> dict[str, str]:
        return {
            "msb_home": self.msb_home,
            "sandbox": self.sandbox,
            "identity": self.identity,
            "creation": self.creation,
        }

    @classmethod
    def from_document(cls, document: object) -> "PortOwner":
        if not isinstance(document, dict):
            raise PortForwardError("owner document must be an object")
        values = tuple(
            document.get(field)
            for field in ("msb_home", "sandbox", "identity", "creation")
        )
        if any(not isinstance(value, str) for value in values):
            raise PortForwardError("owner document has invalid fields")
        return cls(*values)  # type: ignore[arg-type]


@dataclass(frozen=True)
class DesiredState:
    owner: PortOwner
    revision: int
    mappings: tuple[PortMapping, ...]

    def __post_init__(self) -> None:
        if not _plain_int(self.revision) or self.revision < 1:
            raise PortForwardError("desired revision must be a positive integer")
        validate_mapping_set(self.mappings)

    def document(self) -> dict[str, object]:
        return {
            "schema": _STATE_SCHEMA,
            "owner": self.owner.document(),
            "revision": self.revision,
            "mappings": [mapping.document() for mapping in self.mappings],
        }

    @classmethod
    def from_document(cls, document: object) -> "DesiredState":
        if not isinstance(document, dict) or document.get("schema") != _STATE_SCHEMA:
            raise PortForwardError("desired state has an unsupported schema")
        revision = document.get("revision")
        mappings = document.get("mappings")
        if not _plain_int(revision) or not isinstance(mappings, list):
            raise PortForwardError("desired state has invalid fields")
        return cls(
            PortOwner.from_document(document.get("owner")),
            revision,
            tuple(PortMapping.from_document(item) for item in mappings),
        )


@dataclass(frozen=True)
class HelperStatus:
    owner: PortOwner
    revision: int
    state: ForwardState
    diagnostic: str = ""
    helper_pid: int | None = None
    helper_start_time: int | None = None
    ssh_pid: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostic", sanitize_port_diagnostic(self.diagnostic))

    def document(self) -> dict[str, object]:
        return {
            "schema": _STATE_SCHEMA,
            "owner": self.owner.document(),
            "revision": self.revision,
            "state": self.state.value,
            "diagnostic": self.diagnostic,
            "helper": {
                "pid": self.helper_pid,
                "start_time": self.helper_start_time,
            },
            "ssh": {"pid": self.ssh_pid},
        }

    @classmethod
    def from_document(cls, document: object) -> "HelperStatus":
        if not isinstance(document, dict) or document.get("schema") != _STATE_SCHEMA:
            raise PortForwardError("helper status has an unsupported schema")
        revision = document.get("revision")
        diagnostic = document.get("diagnostic", "")
        helper = document.get("helper")
        ssh = document.get("ssh")
        if (
            not _plain_int(revision)
            or not isinstance(diagnostic, str)
            or not isinstance(helper, dict)
            or not isinstance(ssh, dict)
        ):
            raise PortForwardError("helper status has invalid fields")
        try:
            state = ForwardState(document.get("state"))
        except (TypeError, ValueError) as error:
            raise PortForwardError("helper status state is invalid") from error
        helper_pid = _optional_int(helper.get("pid"))
        helper_start = _optional_int(helper.get("start_time"))
        ssh_pid = _optional_int(ssh.get("pid"))
        return cls(
            PortOwner.from_document(document.get("owner")),
            revision,
            state,
            diagnostic,
            helper_pid,
            helper_start,
            ssh_pid,
        )


@dataclass(frozen=True)
class ProcessLease:
    pid: int
    start_time: int

    def document(self) -> dict[str, int]:
        return {"pid": self.pid, "start_time": self.start_time}

    @classmethod
    def from_document(cls, document: object) -> "ProcessLease":
        if not isinstance(document, dict):
            raise PortForwardError("helper lease must be an object")
        pid = document.get("pid")
        start_time = document.get("start_time")
        if not _plain_int(pid) or not _plain_int(start_time) or pid <= 0 or start_time <= 0:
            raise PortForwardError("helper lease has invalid fields")
        return cls(pid, start_time)


@dataclass(frozen=True)
class OwnerPaths:
    directory: Path

    @property
    def desired(self) -> Path:
        return self.directory / "desired.json"

    @property
    def status(self) -> Path:
        return self.directory / "status.json"

    @property
    def lease(self) -> Path:
        return self.directory / "helper.pid"

    @property
    def helper_lock(self) -> Path:
        return self.directory / "helper.lock"

    @property
    def mutation_lock(self) -> Path:
        return self.directory / "desired.lock"


@dataclass(frozen=True)
class ForwardingKey:
    private: Path
    public: Path


@dataclass(frozen=True)
class PortCommand:
    selector: str | None
    publish: tuple[str, ...] = ()
    unpublish: tuple[str, ...] = ()
    json_output: bool = False


def _find_ssh_tool(name):
    if os.name != "nt":
        return shutil.which(name)
    from .windows_host import find_git, find_program

    native = Path(os.environ["SystemRoot"]) / "System32/OpenSSH" / (name + ".exe")
    if native.is_file():
        return str(native)
    git = find_git()
    if git:
        bundled = Path(git).parent.parent / "usr/bin" / (name + ".exe")
        if bundled.is_file():
            return str(bundled)
    return find_program(name)


@dataclass(frozen=True)
class PortRuntimeDependencies:
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    which: Callable[[str], str | None] = _find_ssh_tool
    kill: Callable[[int, int], None] = os.kill
    resolve_sandbox: Callable[[str | None, str], str] | None = None


def _plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if not _plain_int(value):
        raise PortForwardError("process identity must be an integer")
    return value


def sanitize_port_diagnostic(value: str) -> str:
    """Bound untrusted provider text before persistence or terminal display."""

    rendered = sanitize_session_display(value.strip())
    if len(rendered) > _DIAGNOSTIC_LIMIT:
        return rendered[: _DIAGNOSTIC_LIMIT - 3] + "..."
    return rendered


def _validate_port(value: int, *, field: str) -> None:
    if not _plain_int(value) or not 1 <= value <= 65535:
        raise PortForwardError(f"{field} must be from 1 through 65535")


def _parse_port(value: str, *, field: str) -> int:
    if not value.isascii() or not value.isdecimal() or value.startswith("0"):
        raise PortForwardError(f"{field} must be a canonical number from 1 through 65535")
    parsed = int(value)
    _validate_port(parsed, field=field)
    return parsed


def parse_port_spec(text: str) -> PortSpec:
    """Parse one Docker-style logical TCP mapping without host effects."""

    if not isinstance(text, str) or not text:
        raise PortForwardError("port specification must not be empty")
    address: str | None = None
    remainder = text
    if remainder.startswith("["):
        end = remainder.find("]")
        if end < 0 or remainder[end + 1 : end + 2] != ":":
            raise PortForwardError("IPv6 host addresses must use [ADDRESS]:PORT")
        address = remainder[1:end]
        remainder = remainder[end + 2 :]
        if not address:
            raise PortForwardError("host address must not be empty")
    protocol_text = "tcp"
    protocol_explicit = False
    if "/" in remainder:
        remainder, separator, protocol_text = remainder.rpartition("/")
        if not separator or not protocol_text or "/" in remainder:
            raise PortForwardError("port specification has an invalid protocol suffix")
        protocol_explicit = True
    try:
        protocol = PortProtocol(protocol_text.lower())
    except ValueError as error:
        if protocol_text.lower() in {"udp", "udp4", "udp6"}:
            raise PortForwardError("UDP port publishing is not supported") from error
        raise PortForwardError(
            "protocol must be one of tcp, tcp4, or tcp6"
        ) from error
    parts = remainder.split(":")
    if address is not None:
        if len(parts) != 2:
            raise PortForwardError("address form requires HOST_PORT:SANDBOX_PORT")
        host_text, sandbox_text = parts
    elif len(parts) == 1:
        host_text = ""
        sandbox_text = parts[0]
    elif len(parts) == 2:
        host_text, sandbox_text = parts
    elif len(parts) == 3:
        address, host_text, sandbox_text = parts
        if not address:
            raise PortForwardError("host address must not be empty")
    else:
        if ":" in remainder:
            raise PortForwardError("IPv6 host addresses must be bracketed")
        raise PortForwardError("port specification has too many fields")
    sandbox_port = _parse_port(sandbox_text, field="sandbox port")
    host_port = _parse_port(host_text, field="host port") if host_text else None
    if address is not None:
        try:
            parsed_address = ipaddress.ip_address(address)
        except ValueError as error:
            raise PortForwardError(f"invalid host address {address!r}") from error
        address = parsed_address.compressed
        if protocol is PortProtocol.TCP4 and parsed_address.version != 4:
            raise PortForwardError("tcp4 requires an IPv4 host address")
        if protocol is PortProtocol.TCP6 and parsed_address.version != 6:
            raise PortForwardError("tcp6 requires an IPv6 host address")
    return PortSpec(address, host_port, sandbox_port, protocol, protocol_explicit)


def ipv6_loopback_available() -> bool:
    if not socket.has_ipv6:
        return False
    candidate: socket.socket | None = None
    try:
        candidate = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        candidate.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        candidate.bind(("::1", 0))
    except OSError:
        return False
    finally:
        if candidate is not None:
            candidate.close()
    return True


def listener_addresses(
    spec: PortSpec, *, ipv6_available: bool | None = None
) -> tuple[str, ...]:
    if spec.host_address is not None:
        return (spec.host_address,)
    if spec.protocol is PortProtocol.TCP4:
        return ("127.0.0.1",)
    if spec.protocol is PortProtocol.TCP6:
        if ipv6_available is False or (
            ipv6_available is None and not ipv6_loopback_available()
        ):
            raise PortForwardError("IPv6 loopback is unavailable on this host")
        return ("::1",)
    available = ipv6_loopback_available() if ipv6_available is None else ipv6_available
    return ("127.0.0.1", "::1") if available else ("127.0.0.1",)


def resolve_port_spec(
    spec: PortSpec,
    *,
    ipv6_available: bool | None = None,
    allocate: Callable[[Sequence[str]], int] | None = None,
) -> PortMapping:
    addresses = listener_addresses(spec, ipv6_available=ipv6_available)
    host_port = spec.host_port
    if host_port is None:
        host_port = (allocate or allocate_ephemeral_port)(addresses)
    return PortMapping(
        tuple(Listener(address, host_port) for address in addresses),
        spec.sandbox_port,
        spec.protocol,
        spec.host_address is not None,
    )


def allocate_ephemeral_port(addresses: Sequence[str]) -> int:
    """Allocate one currently free port across the mapping's listener set."""

    if not addresses:
        raise PortForwardError("ephemeral allocation requires a listener address")
    last_error: OSError | None = None
    for _attempt in range(64):
        reservations: list[socket.socket] = []
        try:
            first = _bind_reservation(addresses[0], 0)
            reservations.append(first)
            port = first.getsockname()[1]
            for address in addresses[1:]:
                reservations.append(_bind_reservation(address, port))
            return port
        except OSError as error:
            last_error = error
        finally:
            for reservation in reservations:
                reservation.close()
    detail = f": {last_error}" if last_error is not None else ""
    raise PortForwardError(f"could not allocate a shared ephemeral host port{detail}")


def _bind_reservation(address: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    reservation = socket.socket(family, socket.SOCK_STREAM)
    try:
        # On Windows SO_REUSEADDR can steal an active listener.
        option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
        reservation.setsockopt(socket.SOL_SOCKET, option, 1)
        if family == socket.AF_INET6:
            reservation.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        reservation.bind((address, port))
        reservation.listen(1)
        return reservation
    except BaseException:
        reservation.close()
        raise


def listeners_are_available(listeners: Sequence[Listener]) -> bool:
    reservations: list[socket.socket] = []
    try:
        for listener in listeners:
            reservations.append(_bind_reservation(listener.address, listener.port))
    except OSError as error:
        if error.errno in {errno.EADDRINUSE, errno.EACCES, errno.EADDRNOTAVAIL} or (
            os.name == "nt" and error.winerror in {10013, 10048, 10049}
        ):
            return False
        raise
    finally:
        for reservation in reservations:
            reservation.close()
    return True


def validate_mapping_set(mappings: Sequence[PortMapping]) -> None:
    seen_mappings: set[PortMapping] = set()
    listeners: list[tuple[Listener, PortMapping]] = []
    for mapping in mappings:
        if not isinstance(mapping, PortMapping):
            raise PortForwardError("desired state contains an invalid mapping")
        if mapping in seen_mappings:
            raise PortForwardError(f"duplicate port mapping {mapping.canonical()}")
        seen_mappings.add(mapping)
        for listener in mapping.listeners:
            for existing_listener, existing_mapping in listeners:
                if _listeners_overlap(listener, existing_listener):
                    raise PortForwardError(
                        f"host listener {listener.display()} conflicts with "
                        f"{existing_mapping.canonical()}"
                    )
            listeners.append((listener, mapping))


def _listeners_overlap(first: Listener, second: Listener) -> bool:
    if first.family != second.family or first.port != second.port:
        return False
    if first.address == second.address:
        return True
    return ipaddress.ip_address(first.address).is_unspecified or ipaddress.ip_address(
        second.address
    ).is_unspecified


def effective_msb_home(environment: Mapping[str, str]) -> str:
    configured = environment.get("MSB_HOME")
    if configured:
        candidate = configured
    else:
        home = environment.get("HOME")
        if not home:
            raise PortForwardError("HOME is required to locate Microsandbox state")
        candidate = os.path.join(home, ".microsandbox")
    if not os.path.isabs(candidate):
        candidate = os.path.abspath(candidate)
    return os.path.realpath(candidate)


def forwarding_root(environment: Mapping[str, str]) -> Path:
    configured = environment.get("XDG_STATE_HOME")
    if configured:
        if not os.path.isabs(configured):
            raise PortForwardError("XDG_STATE_HOME must be an absolute path")
        base = configured
    else:
        home = environment.get("HOME")
        if not home or not os.path.isabs(home):
            raise PortForwardError("HOME is required to locate private LibreSBX state")
        base = os.path.join(home, ".local", "state")
    return Path(os.path.normpath(base)) / "libresbx" / "ports"


def owner_paths(owner: PortOwner, environment: Mapping[str, str]) -> OwnerPaths:
    return OwnerPaths(forwarding_root(environment) / owner.digest)


def owner_from_labels(
    sandbox: str,
    labels: Mapping[str, object],
    environment: Mapping[str, str],
) -> PortOwner:
    if labels.get(_MANAGED_LABEL) != "true":
        raise PortForwardError(
            "ports requires a LibreSBX-managed sandbox; launch it with 'sbx run' first"
        )
    identity = labels.get(_IDENTITY_LABEL)
    creation = labels.get(_CREATION_LABEL)
    if not isinstance(identity, str) or not isinstance(creation, str):
        raise PortForwardError("managed sandbox has incomplete ownership labels")
    return PortOwner(effective_msb_home(environment), sandbox, identity, creation)


def owner_from_plan(
    *,
    sandbox: str,
    identity: str,
    creation: str | None,
    environment: Mapping[str, str],
) -> PortOwner | None:
    if creation is None:
        return None
    try:
        return PortOwner(effective_msb_home(environment), sandbox, identity, creation)
    except PortForwardError:
        return None


def _digest(document: Mapping[str, object]) -> str:
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def ensure_private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        if not private_directory(path):
            raise PortForwardError(f"forwarding state directory is not private: {path}")
        return
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as error:
        raise PortForwardError(f"could not inspect forwarding state directory: {error}") from error
    if mode & 0o077:
        path.chmod(0o700)


def atomic_write_json(path: Path, document: Mapping[str, object]) -> None:
    ensure_private_directory(path.parent)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            json.dump(document, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == "nt":
            return
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _read_json(path: Path) -> object:
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        raise
    except (OSError, json.JSONDecodeError) as error:
        raise PortForwardError(f"could not read {path.name}: {error}") from error


def read_desired(paths: OwnerPaths, *, expected: PortOwner | None = None) -> DesiredState | None:
    try:
        desired = DesiredState.from_document(_read_json(paths.desired))
    except FileNotFoundError:
        return None
    if expected is not None and desired.owner != expected:
        raise PortForwardError("desired state owner does not match its namespace")
    return desired


def write_desired(paths: OwnerPaths, desired: DesiredState) -> None:
    atomic_write_json(paths.desired, desired.document())


def read_status(paths: OwnerPaths, *, expected: PortOwner | None = None) -> HelperStatus | None:
    try:
        status = HelperStatus.from_document(_read_json(paths.status))
    except FileNotFoundError:
        return None
    if expected is not None and status.owner != expected:
        raise PortForwardError("helper status owner does not match its namespace")
    return status


def write_status(paths: OwnerPaths, status: HelperStatus) -> None:
    atomic_write_json(paths.status, status.document())


def read_lease(paths: OwnerPaths) -> ProcessLease | None:
    try:
        return ProcessLease.from_document(_read_json(paths.lease))
    except FileNotFoundError:
        return None
    except PortForwardError:
        return None


def write_lease(paths: OwnerPaths, lease: ProcessLease) -> None:
    atomic_write_json(paths.lease, lease.document())


def proc_start_time(pid: int, *, proc_root: Path = Path("/proc")) -> int | None:
    if os.name == "nt" and proc_root == Path("/proc"):
        try:
            return int(psutil.Process(pid).create_time() * 10**7)
        except psutil.Error:
            return None
    if sys.platform == "darwin" and proc_root == Path("/proc"):
        from .darwin_processes import start_time

        return start_time(pid)
    try:
        content = (proc_root / str(pid) / "stat").read_text()
        end = content.rfind(")")
        fields = content[end + 2 :].split()
        return int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def current_process_lease(*, proc_root: Path = Path("/proc")) -> ProcessLease:
    pid = os.getpid()
    start_time = proc_start_time(pid, proc_root=proc_root)
    if start_time is None:
        raise PortForwardError("could not read helper process start time")
    return ProcessLease(pid, start_time)


def lease_is_live(lease: ProcessLease | None, *, proc_root: Path = Path("/proc")) -> bool:
    return lease is not None and proc_start_time(lease.pid, proc_root=proc_root) == lease.start_time


@contextmanager
def mutation_lock(paths: OwnerPaths) -> Iterator[None]:
    ensure_private_directory(paths.directory)
    descriptor = os.open(paths.mutation_lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def acquire_helper_lock(paths: OwnerPaths) -> int | None:
    ensure_private_directory(paths.directory)
    descriptor = os.open(paths.helper_lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def forwarding_key(owner: PortOwner, environment: Mapping[str, str]) -> ForwardingKey:
    directory = forwarding_root(environment) / "keys" / owner.provider_digest
    return ForwardingKey(directory / "id_ed25519", directory / "id_ed25519.pub")


def ensure_forwarding_key(
    owner: PortOwner,
    *,
    executable: str,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies | None = None,
) -> ForwardingKey:
    dependencies = dependencies or PortRuntimeDependencies()
    key = forwarding_key(owner, environment)
    ensure_private_directory(key.private.parent)
    lock_path = key.private.parent / "key.lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        private_exists = key.private.is_file()
        public_exists = key.public.is_file()
        if private_exists != public_exists:
            for path in (key.private, key.public):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            private_exists = public_exists = False
        if not private_exists:
            ssh_keygen = dependencies.which("ssh-keygen")
            if not ssh_keygen or not os.path.isabs(ssh_keygen):
                raise PortForwardError("OpenSSH ssh-keygen is required for port publishing")
            completed = dependencies.run(
                (ssh_keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(key.private)),
                env=dict(environment),
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                text=True,
                timeout=_STARTUP_TIMEOUT_SECONDS,
            )
            if completed.returncode != 0:
                detail = sanitize_port_diagnostic(completed.stderr or completed.stdout or "unknown error")
                raise PortForwardError(f"could not create forwarding SSH key: {detail}")
        key.private.chmod(0o600)
        key.public.chmod(0o600)
        completed = dependencies.run(
            (executable, "ssh", "authorize", "--file", str(key.public)),
            env=dict(environment),
            check=False,
            capture_output=True,
            text=True,
            timeout=_STARTUP_TIMEOUT_SECONDS,
        )
        if completed.returncode != 0:
            detail = sanitize_port_diagnostic(completed.stderr or completed.stdout or "unknown error")
            raise PortForwardError(f"could not authorize forwarding SSH key: {detail}")
    except (OSError, subprocess.SubprocessError) as error:
        raise PortForwardError(f"could not prepare forwarding SSH key: {error}") from error
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
    return key


def ssh_forward_argv(
    desired: DesiredState,
    *,
    executable: str,
    ssh_executable: str,
    key: ForwardingKey,
) -> tuple[str, ...]:
    if not os.path.isabs(executable) or not os.path.isabs(ssh_executable):
        raise PortForwardError("forwarding executables must be absolute paths")
    native = os.name == "nt" and Path(ssh_executable).parent.name.lower() == "openssh"
    command = (Path(executable).as_posix(), "ssh", "serve", desired.owner.sandbox, "--stdio")
    proxy = subprocess.list2cmdline(command) if native else shlex.join(command)
    argv = [
        ssh_executable,
        "-F",
        "none" if native else "/dev/null",
        "-N",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=NUL" if native else "UserKnownHostsFile=/dev/null",
        "-o",
        f"ProxyCommand={proxy}",
        "-i",
        str(key.private),
    ]
    for mapping in desired.mappings:
        for listener in mapping.listeners:
            address = (
                f"[{listener.address}]"
                if listener.family == socket.AF_INET6
                else listener.address
            )
            argv.extend(
                ("-L", f"{address}:{listener.port}:127.0.0.1:{mapping.sandbox_port}")
            )
    argv.append("root@msb-direct-tcpip")
    return tuple(argv)


def helper_is_live(paths: OwnerPaths) -> bool:
    return lease_is_live(read_lease(paths))


def signal_helper(
    paths: OwnerPaths,
    signal_number: int,
    *,
    dependencies: PortRuntimeDependencies | None = None,
) -> bool:
    dependencies = dependencies or PortRuntimeDependencies()
    lease = read_lease(paths)
    if not lease_is_live(lease):
        return False
    assert lease is not None
    try:
        dependencies.kill(lease.pid, signal_number)
    except ProcessLookupError:
        return False
    except OSError as error:
        raise PortForwardError(f"could not signal forwarding helper: {error}") from error
    return True


def launch_helper(
    desired: DesiredState,
    *,
    paths: OwnerPaths,
    executable: str,
    key: ForwardingKey,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies | None = None,
) -> None:
    dependencies = dependencies or PortRuntimeDependencies()
    if not desired.mappings:
        return
    if helper_is_live(paths):
        if os.name != "nt":
            signal_helper(paths, signal.SIGHUP, dependencies=dependencies)
        return
    ssh_executable = dependencies.which("ssh")
    if not ssh_executable or not os.path.isabs(ssh_executable):
        raise PortForwardError("OpenSSH ssh is required for port publishing")
    deadline = dependencies.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while True:
        response = _spawn_helper_once(
            desired,
            paths=paths,
            executable=executable,
            ssh_executable=ssh_executable,
            key=key,
            environment=environment,
            dependencies=dependencies,
            timeout=max(0.0, deadline - dependencies.monotonic()),
        )
        if response == "ready" or _matching_helper_handoff(paths, desired):
            return
        while dependencies.monotonic() < deadline:
            if _matching_helper_handoff(paths, desired):
                return
            lock = acquire_helper_lock(paths)
            if lock is not None:
                os.close(lock)
                break
            dependencies.sleep(_PROCESS_POLL_SECONDS)
        if dependencies.monotonic() >= deadline:
            raise PortForwardError(
                "forwarding helper handoff did not produce a live matching helper"
            )


def _spawn_helper_once(
    desired: DesiredState,
    *,
    paths: OwnerPaths,
    executable: str,
    ssh_executable: str,
    key: ForwardingKey,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies,
    timeout: float,
) -> str:
    # Windows handles are not POSIX file descriptors. Use the helper's
    # dedicated stdout pipe for the same one-line startup handshake.
    if os.name == "nt":
        write_fd = 1
    else:
        read_fd, write_fd = os.pipe()
    argv = (
        sys.executable,
        "-m",
        "libresbx.port_forward_helper",
        "--state-dir",
        str(paths.directory),
        "--msb",
        executable,
        "--ssh",
        ssh_executable,
        "--key",
        str(key.private),
        "--ready-fd",
        str(write_fd),
    )
    if os.name == "nt":
        child = dependencies.popen(
            argv, env=dict(environment), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        with child.stdout as stream:
            if not pipe_ready(stream.fileno(), timeout):
                raise PortForwardError("forwarding helper startup timed out")
            response = stream.readline(128).decode("utf-8", "replace").strip()
        if response not in {"ready", "already-running"}:
            raise PortForwardError(f"forwarding helper startup failed: {response}")
        return response
    try:
        dependencies.popen(
            argv,
            env=dict(environment),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            pass_fds=(write_fd,),
        )
    except (OSError, ValueError) as error:
        os.close(read_fd)
        os.close(write_fd)
        raise PortForwardError(f"could not start forwarding helper: {error}") from error
    os.close(write_fd)
    try:
        ready, _writeable, _errors = select.select((read_fd,), (), (), timeout)
        if not ready:
            raise PortForwardError("forwarding helper did not start within 5 seconds")
        response = os.read(read_fd, 128).decode("utf-8", "replace").strip()
        if response not in {"ready", "already-running"}:
            raise PortForwardError(
                f"forwarding helper startup failed: {response or 'no diagnostic'}"
            )
        return response
    finally:
        os.close(read_fd)


def _matching_helper_handoff(paths: OwnerPaths, desired: DesiredState) -> bool:
    lease = read_lease(paths)
    if not lease_is_live(lease):
        return False
    try:
        status = read_status(paths, expected=desired.owner)
    except PortForwardError:
        return False
    return (
        status is not None
        and status.helper_pid == lease.pid
        and status.helper_start_time == lease.start_time
    )


def wait_for_revision(
    paths: OwnerPaths,
    owner: PortOwner,
    revision: int,
    *,
    require_active: bool,
    require_settled: bool = False,
    dependencies: PortRuntimeDependencies | None = None,
    timeout: float = _APPLY_TIMEOUT_SECONDS,
) -> HelperStatus:
    dependencies = dependencies or PortRuntimeDependencies()
    deadline = dependencies.monotonic() + timeout
    latest: HelperStatus | None = None
    while dependencies.monotonic() < deadline:
        latest = read_status(paths, expected=owner)
        if latest is not None and latest.revision == revision:
            if latest.state is ForwardState.ACTIVE:
                return latest
            if require_active and latest.state is ForwardState.CONFLICT:
                raise PortForwardError(
                    latest.diagnostic or "one or more exact host listeners are busy"
                )
            if not require_active and (
                not require_settled or latest.state is not ForwardState.RECONNECTING
            ):
                return latest
        if not helper_is_live(paths):
            break
        dependencies.sleep(_PROCESS_POLL_SECONDS)
    detail = (
        latest.diagnostic
        if latest is not None and latest.diagnostic
        else "helper did not apply the requested mapping set"
    )
    raise PortForwardError(detail)


def cleanup_owner_state(
    owner: PortOwner,
    *,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies | None = None,
) -> None:
    dependencies = dependencies or PortRuntimeDependencies()
    paths = owner_paths(owner, environment)
    with mutation_lock(paths):
        _cleanup_owner_state_locked(paths, dependencies=dependencies)


def _cleanup_owner_state_locked(
    paths: OwnerPaths,
    *,
    dependencies: PortRuntimeDependencies,
) -> None:
    _stop_helper_locked(paths, dependencies=dependencies)
    for path in (paths.desired, paths.status):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    _remove_empty_owner_directory(paths)


def _stop_helper_locked(
    paths: OwnerPaths,
    *,
    dependencies: PortRuntimeDependencies,
) -> None:
    lease = read_lease(paths)
    if lease_is_live(lease):
        assert lease is not None
        try:
            dependencies.kill(lease.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as error:
            raise PortForwardError(f"could not stop forwarding helper: {error}") from error
        deadline = dependencies.monotonic() + _LEASE_WAIT_SECONDS
        while lease_is_live(lease) and dependencies.monotonic() < deadline:
            dependencies.sleep(_PROCESS_POLL_SECONDS)
        if lease_is_live(lease):
            try:
                # Helpers are launched as session leaders. Kill their private
                # process group so a wedged helper cannot orphan its SSH child.
                if os.name == "nt":
                    dependencies.kill(lease.pid, signal.SIGTERM)
                else:
                    dependencies.kill(-lease.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError as error:
                raise PortForwardError(
                    f"could not terminate forwarding helper: {error}"
                ) from error
            deadline = dependencies.monotonic() + _FORCE_STOP_TIMEOUT_SECONDS
            while lease_is_live(lease) and dependencies.monotonic() < deadline:
                dependencies.sleep(_PROCESS_POLL_SECONDS)
        if lease_is_live(lease):
            raise PortForwardError("forwarding helper did not terminate")
    try:
        paths.lease.unlink()
    except FileNotFoundError:
        pass


def _retire_stopped_state_locked(
    paths: OwnerPaths,
    desired: DesiredState,
    *,
    dependencies: PortRuntimeDependencies,
) -> None:
    _stop_helper_locked(paths, dependencies=dependencies)
    write_stopped_status(paths, desired)


def write_stopped_status(paths: OwnerPaths, desired: DesiredState) -> None:
    write_status(
        paths,
        HelperStatus(
            desired.owner,
            desired.revision,
            ForwardState.WAITING,
            "sandbox is stopped",
        ),
    )


def cleanup_stopped_sandbox(
    sandbox: str,
    labels: Mapping[str, object],
    *,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies | None = None,
) -> None:
    """Retire host forwarding processes while preserving retained mappings."""

    try:
        owner = owner_from_labels(sandbox, labels, environment)
    except PortForwardError:
        return
    dependencies = dependencies or PortRuntimeDependencies()
    paths = owner_paths(owner, environment)
    if not paths.directory.exists():
        return
    with mutation_lock(paths):
        desired = read_desired(paths, expected=owner)
        if desired is None:
            if read_lease(paths) is not None or paths.status.exists():
                _cleanup_owner_state_locked(paths, dependencies=dependencies)
            return
        if not desired.mappings:
            _cleanup_owner_state_locked(paths, dependencies=dependencies)
            return
        _retire_stopped_state_locked(
            paths,
            desired,
            dependencies=dependencies,
        )


def cleanup_removed_sandbox(
    sandbox: str,
    labels: Mapping[str, object],
    *,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies | None = None,
) -> None:
    try:
        owner = owner_from_labels(sandbox, labels, environment)
    except PortForwardError:
        return
    dependencies = dependencies or PortRuntimeDependencies()
    paths = owner_paths(owner, environment)
    if not paths.directory.exists():
        return
    with mutation_lock(paths):
        desired = read_desired(paths, expected=owner)
        if desired is None and read_lease(paths) is None and not paths.status.exists():
            return
        _cleanup_owner_state_locked(paths, dependencies=dependencies)


def has_desired_mappings(
    owner: PortOwner | None, *, environment: Mapping[str, str]
) -> bool:
    if owner is None:
        return False
    desired = read_desired(owner_paths(owner, environment), expected=owner)
    return desired is not None and bool(desired.mappings)


def _remove_empty_owner_directory(paths: OwnerPaths) -> None:
    # Lock inodes remain as harmless coordination metadata. Unlinking either
    # while a concurrent process holds it would let a new process lock a
    # different inode and violate serialization.
    try:
        paths.directory.rmdir()
    except OSError:
        pass


def reconcile_owned_ports(
    owner: PortOwner | None,
    *,
    executable: str,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies | None = None,
) -> bool:
    """Restart a missing helper only when this owner retains mappings."""

    if owner is None:
        return False
    dependencies = dependencies or PortRuntimeDependencies()
    paths = owner_paths(owner, environment)
    desired = read_desired(paths, expected=owner)
    if desired is None or not desired.mappings:
        return False
    if helper_is_live(paths):
        return True
    key = ensure_forwarding_key(
        owner,
        executable=executable,
        environment=environment,
        dependencies=dependencies,
    )
    launch_helper(
        desired,
        paths=paths,
        executable=executable,
        key=key,
        environment=environment,
        dependencies=dependencies,
    )
    return True


def _provider_document(
    run: Callable[..., subprocess.CompletedProcess[str]],
    argv: Sequence[str],
    environment: Mapping[str, str],
    operation: str,
) -> object:
    try:
        completed = run(
            tuple(argv),
            env=dict(environment),
            check=False,
            capture_output=True,
            text=True,
            timeout=_STARTUP_TIMEOUT_SECONDS,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise PortForwardError(f"could not {operation}: {error}") from error
    if completed.returncode != 0:
        detail = sanitize_port_diagnostic(completed.stderr or completed.stdout or "unknown error")
        raise PortForwardError(f"could not {operation}: {detail}")
    try:
        return json.loads(completed.stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise PortForwardError(f"Microsandbox returned invalid JSON while trying to {operation}") from error


def _inspection_labels(document: Mapping[str, object]) -> Mapping[str, object]:
    active = document.get("active_config")
    if isinstance(active, dict):
        labels = active.get("labels")
        return labels if isinstance(labels, dict) else {}
    if document.get("status") in {"Stopped", "Crashed"}:
        configured = document.get("config")
        if isinstance(configured, dict):
            labels = configured.get("labels")
            return labels if isinstance(labels, dict) else {}
    return {}


def select_port_owner(
    selector: str | None,
    *,
    executable: str,
    environment: Mapping[str, str],
    current_directory: str,
    dependencies: PortRuntimeDependencies | None = None,
) -> tuple[PortOwner, str | None]:
    dependencies = dependencies or PortRuntimeDependencies()
    if dependencies.resolve_sandbox is None:
        raise PortForwardError("ports sandbox selection is not configured")
    try:
        selected_name = dependencies.resolve_sandbox(selector, current_directory)
    except SandboxResolutionError as error:
        if error.reason is SandboxResolutionReason.MISSING:
            subject = "current directory" if selector is None else f"selector {selector!r}"
            raise PortForwardError(f"No managed sandbox matches {subject}") from error
        if error.reason is SandboxResolutionReason.INVALID:
            raise PortForwardError("ports requires one sandbox; '/' is not valid") from error
        joined = ", ".join(sanitize_session_display(name) for name in error.candidates)
        raise PortForwardError(
            f"Sandbox selector {selector or current_directory!r} is ambiguous: {joined}"
        ) from error
    inspected = _provider_document(
        dependencies.run,
        (executable, "inspect", "--format", "json", selected_name),
        environment,
        "inspect sandbox",
    )
    if not isinstance(inspected, dict):
        raise PortForwardError("Microsandbox inspect JSON is not an object")
    labels = _inspection_labels(inspected)
    if labels.get(_MANAGED_LABEL) != "true":
        raise PortForwardError(
            f"Sandbox {selected_name!r} is not managed by LibreSBX"
        )
    owner = owner_from_labels(selected_name, labels, environment)
    status = inspected.get("status")
    return owner, status if isinstance(status, str) else None


def _revalidate_port_owner(
    owner: PortOwner,
    *,
    executable: str,
    environment: Mapping[str, str],
    dependencies: PortRuntimeDependencies,
) -> str | None:
    inspected = _provider_document(
        dependencies.run,
        (executable, "inspect", "--format", "json", owner.sandbox),
        environment,
        "inspect sandbox after acquiring the forwarding lock",
    )
    if not isinstance(inspected, dict):
        raise PortForwardError("Microsandbox inspect JSON is not an object")
    current = owner_from_labels(
        owner.sandbox, _inspection_labels(inspected), environment
    )
    if current != owner:
        raise PortForwardError(
            f"Sandbox {owner.sandbox!r} changed while the ports request was waiting"
        )
    status = inspected.get("status")
    return status if isinstance(status, str) else None


def _mapping_sort_key(mapping: PortMapping) -> tuple[object, ...]:
    return (
        mapping.host_port,
        mapping.sandbox_port,
        mapping.protocol.value,
        tuple(listener.address for listener in mapping.listeners),
    )


def _mapping_matches_spec(mapping: PortMapping, spec: PortSpec) -> bool:
    if spec.host_port is None:
        return False
    if (
        mapping.host_port != spec.host_port
        or mapping.sandbox_port != spec.sandbox_port
        or mapping.protocol is not spec.protocol
        or mapping.explicit_host != (spec.host_address is not None)
    ):
        return False
    if spec.host_address is None:
        return True
    return len(mapping.listeners) == 1 and mapping.listeners[0].address == spec.host_address


def _mapping_matches_unpublish_spec(mapping: PortMapping, spec: PortSpec) -> bool:
    if spec.host_port is not None:
        return _mapping_matches_spec(mapping, spec)
    if mapping.sandbox_port != spec.sandbox_port:
        return False
    return not spec.protocol_explicit or mapping.protocol is spec.protocol


def _next_revision(previous: DesiredState | None) -> int:
    return 1 if previous is None else previous.revision + 1


def _raise_infrastructure(error: PortForwardError) -> InfrastructureFailure:
    return InfrastructureFailure(str(error), stream=OutputStream.STDERR)


def execute_ports_command(
    command: PortCommand,
    *,
    executable: str,
    environment: Mapping[str, str],
    current_directory: str,
    dependencies: PortRuntimeDependencies | None = None,
) -> int:
    """Execute one parsed ports request and emit its deterministic result."""

    dependencies = dependencies or PortRuntimeDependencies()
    if command.publish and command.unpublish:
        raise _raise_infrastructure(
            PortForwardError("--publish and --unpublish cannot be used together")
        )
    try:
        parsed_publish = tuple(parse_port_spec(item) for item in command.publish)
        parsed_unpublish = tuple(parse_port_spec(item) for item in command.unpublish)
        owner, provider_status = select_port_owner(
            command.selector,
            executable=executable,
            environment=environment,
            current_directory=current_directory,
            dependencies=dependencies,
        )
        paths = owner_paths(owner, environment)
        with mutation_lock(paths):
            if parsed_publish or parsed_unpublish:
                provider_status = _revalidate_port_owner(
                    owner,
                    executable=executable,
                    environment=environment,
                    dependencies=dependencies,
                )
            previous = read_desired(paths, expected=owner)
            current = tuple(previous.mappings) if previous is not None else ()
            output_status: HelperStatus | None = None
            provider_stopped = provider_status in _PROVIDER_STOPPED_STATUSES
            if (
                (parsed_publish or parsed_unpublish)
                and provider_status != _PROVIDER_RUNNING_STATUS
                and not provider_stopped
            ):
                raise PortForwardError(
                    f"Sandbox {owner.sandbox!r} state is not stable for port changes; "
                    "retry after it finishes transitioning"
                )

            def apply_nonempty_desired(
                desired: DesiredState,
                *,
                require_active: bool,
                require_settled: bool = False,
            ) -> HelperStatus | None:
                if provider_stopped:
                    write_desired(paths, desired)
                    _retire_stopped_state_locked(
                        paths,
                        desired,
                        dependencies=dependencies,
                    )
                    return None
                assert provider_status == _PROVIDER_RUNNING_STATUS
                key = (
                    forwarding_key(owner, environment)
                    if helper_is_live(paths)
                    else ensure_forwarding_key(
                        owner,
                        executable=executable,
                        environment=environment,
                        dependencies=dependencies,
                    )
                )
                write_desired(paths, desired)
                try:
                    launch_helper(
                        desired,
                        paths=paths,
                        executable=executable,
                        key=key,
                        environment=environment,
                        dependencies=dependencies,
                    )
                    return wait_for_revision(
                        paths,
                        owner,
                        desired.revision,
                        require_active=require_active,
                        require_settled=require_settled,
                        dependencies=dependencies,
                    )
                except PortForwardError:
                    _rollback_desired(
                        previous,
                        failed=desired,
                        paths=paths,
                        dependencies=dependencies,
                    )
                    raise

            if parsed_publish:
                if not current and provider_status != _PROVIDER_RUNNING_STATUS:
                    raise PortForwardError(
                        f"Sandbox {owner.sandbox!r} must be running before its first publish"
                    )
                unique_new: list[PortMapping] = []
                for spec in parsed_publish:
                    if any(_mapping_matches_spec(mapping, spec) for mapping in current):
                        continue
                    mapping = resolve_port_spec(spec)
                    if not any(
                        _mapping_matches_spec(existing, spec)
                        for existing in unique_new
                    ):
                        unique_new.append(mapping)
                candidate = tuple(sorted((*current, *unique_new), key=_mapping_sort_key))
                validate_mapping_set(candidate)
                new_listeners = [
                    listener
                    for mapping in unique_new
                    for listener in mapping.listeners
                ]
                if (
                    provider_status == _PROVIDER_RUNNING_STATUS
                    and new_listeners
                    and not listeners_are_available(new_listeners)
                ):
                    raise PortForwardError(
                        "one or more requested host listeners are already in use"
                    )
                if candidate != current:
                    desired = DesiredState(owner, _next_revision(previous), candidate)
                    apply_nonempty_desired(desired, require_active=True)
                    current = candidate
                elif current:
                    if provider_status == _PROVIDER_RUNNING_STATUS:
                        reconcile_owned_ports(
                            owner,
                            executable=executable,
                            environment=environment,
                            dependencies=dependencies,
                        )
                    elif provider_stopped:
                        assert previous is not None
                        _retire_stopped_state_locked(
                            paths,
                            previous,
                            dependencies=dependencies,
                        )
            elif parsed_unpublish:
                matches: list[PortMapping] = []
                for text, spec in zip(
                    command.unpublish, parsed_unpublish, strict=True
                ):
                    found = tuple(
                        mapping
                        for mapping in current
                        if _mapping_matches_unpublish_spec(mapping, spec)
                    )
                    if not found:
                        raise PortForwardError(f"port mapping {text!r} is not published")
                    if len(found) > 1:
                        candidates = ", ".join(
                            mapping.canonical()
                            for mapping in sorted(found, key=_mapping_sort_key)
                        )
                        raise PortForwardError(
                            f"port mapping {text!r} matches multiple published mappings; "
                            f"use one of: {candidates}"
                        )
                    matches.append(found[0])
                if len(set(matches)) != len(matches):
                    raise PortForwardError("--unpublish contains a duplicate mapping")
                candidate = tuple(mapping for mapping in current if mapping not in matches)
                desired = DesiredState(owner, _next_revision(previous), candidate)
                if candidate:
                    output_status = apply_nonempty_desired(
                        desired,
                        require_active=False,
                        require_settled=True,
                    )
                else:
                    write_desired(paths, desired)
                    _cleanup_owner_state_locked(paths, dependencies=dependencies)
                current = candidate
            else:
                if current:
                    if provider_status == _PROVIDER_RUNNING_STATUS:
                        reconcile_owned_ports(
                            owner,
                            executable=executable,
                            environment=environment,
                            dependencies=dependencies,
                        )
                    elif provider_stopped:
                        assert previous is not None
                        _retire_stopped_state_locked(
                            paths,
                            previous,
                            dependencies=dependencies,
                        )
            if output_status is not None:
                status = output_status
            else:
                status = read_status(paths, expected=owner) if current else None
            _emit_port_list(current, status, json_output=command.json_output)
        return 0
    except (PortForwardError, SessionContractError) as error:
        raise _raise_infrastructure(PortForwardError(str(error))) from error


def _rollback_desired(
    previous: DesiredState | None,
    *,
    failed: DesiredState,
    paths: OwnerPaths,
    dependencies: PortRuntimeDependencies,
) -> None:
    if previous is None or not previous.mappings:
        _cleanup_owner_state_locked(paths, dependencies=dependencies)
        return
    restored = DesiredState(previous.owner, failed.revision + 1, previous.mappings)
    write_desired(paths, restored)
    reloading = (helper_is_live(paths) if os.name == "nt" else
                 signal_helper(paths, signal.SIGHUP, dependencies=dependencies))
    if reloading:
        try:
            wait_for_revision(
                paths,
                restored.owner,
                restored.revision,
                require_active=False,
                dependencies=dependencies,
            )
        except PortForwardError:
            pass


def _emit_port_list(
    mappings: Sequence[PortMapping],
    status: HelperStatus | None,
    *,
    json_output: bool,
) -> None:
    state = status.state if status is not None else None
    if json_output:
        sys.stdout.write(
            json.dumps(
                [mapping.listing_document(state) for mapping in mappings],
                sort_keys=True,
            )
            + "\n"
        )
        return
    for mapping in mappings:
        listeners = ",".join(listener.display() for listener in mapping.listeners)
        state_text = (
            state.value if state is not None else ForwardState.RECONNECTING.value
        )
        sys.stdout.write(
            f"{mapping.canonical()}\t{listeners}\t{state_text}\n"
        )


def helper_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m libresbx.port_forward_helper",
        description="Run one LibreSBX sandbox port-forwarding helper.",
    )
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--msb", required=True)
    parser.add_argument("--ssh", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--ready-fd", type=int)
    return parser
