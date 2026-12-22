"""Focused contracts for sticky host-side sandbox port forwarding."""

from __future__ import annotations

import errno
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

import libresbx.port_forward_helper as helper_module
import libresbx.port_forwards as ports
import libresbx.microsandbox_backend as microsandbox_backend
from libresbx.errors import InfrastructureFailure
from libresbx.port_forward_helper import ForwardingHelper, ProviderObservation
from libresbx.port_forwards import (
    DesiredState,
    ForwardingKey,
    ForwardState,
    HelperStatus,
    Listener,
    OwnerPaths,
    PortCommand,
    PortForwardError,
    PortMapping,
    PortOwner,
    PortProtocol,
    PortRuntimeDependencies,
    ProcessLease,
    acquire_helper_lock,
    atomic_write_json,
    cleanup_owner_state,
    effective_msb_home,
    execute_ports_command,
    ensure_forwarding_key,
    forwarding_key,
    forwarding_root,
    helper_is_live,
    lease_is_live,
    listener_addresses,
    launch_helper,
    mutation_lock,
    owner_from_labels,
    owner_paths,
    parse_port_spec,
    proc_start_time,
    read_desired,
    read_status,
    reconcile_owned_ports,
    resolve_port_spec,
    select_port_owner,
    signal_helper,
    ssh_forward_argv,
    validate_mapping_set,
    wait_for_revision,
    write_desired,
    write_lease,
    write_status,
)
from libresbx.sessions import SandboxRecord, SandboxResolutionError, resolve_ports_sandbox


IDENTITY = "a" * 64
CREATION = "b" * 32


def environment(tmp_path: Path) -> dict[str, str]:
    return {
        "HOME": str(tmp_path / "home"),
        "MSB_HOME": str(tmp_path / "msb"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


def owner(tmp_path: Path, *, name: str = "box") -> PortOwner:
    return PortOwner(str((tmp_path / "msb").resolve()), name, IDENTITY, CREATION)


def mapping(
    host_port: int = 3000,
    sandbox_port: int = 8080,
    *,
    address: str = "127.0.0.1",
    protocol: PortProtocol = PortProtocol.TCP,
    explicit: bool = False,
) -> PortMapping:
    return PortMapping(
        (Listener(address, host_port),),
        sandbox_port,
        protocol,
        explicit,
    )


@pytest.mark.parametrize(
    ("text", "address", "host", "sandbox", "protocol"),
    (
        ("8080", None, None, 8080, PortProtocol.TCP),
        ("3000:8080", None, 3000, 8080, PortProtocol.TCP),
        ("127.0.0.1:3000:8080/tcp4", "127.0.0.1", 3000, 8080, PortProtocol.TCP4),
        ("[::1]:3000:8080/tcp6", "::1", 3000, 8080, PortProtocol.TCP6),
        ("0.0.0.0:443:8443/TCP", "0.0.0.0", 443, 8443, PortProtocol.TCP),
    ),
)
def test_parse_port_spec_accepts_complete_grammar(
    text, address, host, sandbox, protocol
):
    parsed = parse_port_spec(text)

    assert parsed.host_address == address
    assert parsed.host_port == host
    assert parsed.sandbox_port == sandbox
    assert parsed.protocol is protocol


@pytest.mark.parametrize(
    "text",
    (
        "",
        "0",
        "65536",
        "01",
        "3000:0",
        "3000:65536",
        "::1:3000:8080/tcp6",
        "[::1]3000:8080/tcp6",
        "host:3000:8080",
        "127.0.0.1:3000:8080/tcp6",
        "[::1]:3000:8080/tcp4",
        "3000:8080/sctp",
    ),
)
def test_parse_port_spec_rejects_invalid_ranges_families_and_forms(text):
    with pytest.raises(PortForwardError):
        parse_port_spec(text)


@pytest.mark.parametrize("protocol", ("udp", "udp4", "udp6"))
def test_parse_port_spec_rejects_udp_actionably(protocol):
    with pytest.raises(PortForwardError, match="UDP.*not supported"):
        parse_port_spec(f"3000:8080/{protocol}")


def test_default_listener_expansion_respects_protocol_and_ipv6_availability():
    assert listener_addresses(parse_port_spec("8080/tcp"), ipv6_available=True) == (
        "127.0.0.1",
        "::1",
    )
    assert listener_addresses(parse_port_spec("8080/tcp"), ipv6_available=False) == (
        "127.0.0.1",
    )
    assert listener_addresses(parse_port_spec("8080/tcp4"), ipv6_available=True) == (
        "127.0.0.1",
    )
    assert listener_addresses(parse_port_spec("8080/tcp6"), ipv6_available=True) == (
        "::1",
    )
    with pytest.raises(PortForwardError, match="unavailable"):
        listener_addresses(parse_port_spec("8080/tcp6"), ipv6_available=False)


def test_default_tcp_falls_back_when_ipv6_socket_construction_is_unsupported(
    monkeypatch,
):
    real_socket = socket.socket

    def socket_for_available_family(family, *args, **kwargs):
        if family == socket.AF_INET6:
            raise OSError(errno.EAFNOSUPPORT, "address family is unsupported")
        return real_socket(family, *args, **kwargs)

    monkeypatch.setattr(ports.socket, "has_ipv6", True)
    monkeypatch.setattr(ports.socket, "socket", socket_for_available_family)

    assert not ports.ipv6_loopback_available()
    resolved = resolve_port_spec(parse_port_spec("3000:8080/tcp"))
    assert resolved.listeners == (Listener("127.0.0.1", 3000),)


def test_resolved_ephemeral_port_is_stable_mapping_identity():
    calls = []
    resolved = resolve_port_spec(
        parse_port_spec("8080"),
        ipv6_available=True,
        allocate=lambda addresses: calls.append(tuple(addresses)) or 49152,
    )

    assert calls == [("127.0.0.1", "::1")]
    assert resolved.host_port == 49152
    assert resolved.canonical() == "49152:8080/tcp"
    assert PortMapping.from_document(resolved.document()) == resolved


def test_explicit_exposure_and_ipv6_use_canonical_human_forms():
    exposed = resolve_port_spec(parse_port_spec("0.0.0.0:3000:8080/tcp"))
    ipv6 = resolve_port_spec(parse_port_spec("[::1]:3001:8081/tcp6"))

    assert exposed.canonical() == "0.0.0.0:3000:8080/tcp"
    assert ipv6.canonical() == "[::1]:3001:8081/tcp6"
    assert ipv6.listing_document(ForwardState.ACTIVE)["listeners"] == [
        {"address": "::1", "port": 3001}
    ]


def test_mapping_set_rejects_duplicates_and_listener_conflicts():
    first = mapping()
    with pytest.raises(PortForwardError, match="duplicate"):
        validate_mapping_set((first, first))
    with pytest.raises(PortForwardError, match="conflicts"):
        validate_mapping_set((first, mapping(sandbox_port=9090)))


@pytest.mark.parametrize(
    ("wildcard", "specific"),
    (("0.0.0.0", "127.0.0.1"), ("::", "::1")),
)
@pytest.mark.parametrize("reverse", (False, True))
def test_mapping_set_rejects_wildcard_specific_listener_overlap(
    wildcard, specific, reverse
):
    protocol = PortProtocol.TCP6 if ":" in wildcard else PortProtocol.TCP4
    pair = (
        mapping(address=wildcard, protocol=protocol, explicit=True),
        mapping(sandbox_port=9090, address=specific, protocol=protocol, explicit=True),
    )

    with pytest.raises(PortForwardError, match="conflicts"):
        validate_mapping_set(tuple(reversed(pair)) if reverse else pair)


def test_owner_namespace_frames_provider_and_incarnation(tmp_path):
    first = owner(tmp_path)
    replaced = PortOwner(first.msb_home, first.sandbox, first.identity, "c" * 32)
    other_provider = PortOwner(str(tmp_path / "other-msb"), "box", IDENTITY, CREATION)

    assert len({first.digest, replaced.digest, other_provider.digest}) == 3
    assert first.provider_digest == replaced.provider_digest
    assert first.provider_digest != other_provider.provider_digest


def test_owner_derivation_requires_managed_valid_labels(tmp_path):
    env = environment(tmp_path)
    labels = {
        "sbx.managed": "true",
        "sbx.identity": IDENTITY,
        "sbx.creation": CREATION,
    }

    assert owner_from_labels("box", labels, env) == owner(tmp_path)
    with pytest.raises(PortForwardError, match="managed"):
        owner_from_labels("box", {**labels, "sbx.managed": "false"}, env)
    with pytest.raises(PortForwardError, match="identity"):
        owner_from_labels("box", {**labels, "sbx.identity": "bad"}, env)


def test_effective_roots_are_canonical_and_private(tmp_path):
    env = environment(tmp_path)
    assert effective_msb_home(env) == str((tmp_path / "msb").resolve())
    assert forwarding_root(env) == tmp_path / "state" / "libresbx" / "ports"


def test_atomic_desired_and_status_round_trip_with_private_permissions(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 1, (mapping(),))
    status = HelperStatus(selected, 1, ForwardState.ACTIVE, helper_pid=123, helper_start_time=456)

    write_desired(paths, desired)
    write_status(paths, status)

    assert read_desired(paths, expected=selected) == desired
    assert read_status(paths, expected=selected) == status
    assert paths.directory.stat().st_mode & 0o777 == 0o700
    assert paths.desired.stat().st_mode & 0o777 == 0o600
    assert paths.status.stat().st_mode & 0o777 == 0o600


def test_complete_set_revision_rejects_corrupt_or_wrong_owner_state(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    wrong = PortOwner(selected.msb_home, "other", IDENTITY, CREATION)
    write_desired(paths, DesiredState(wrong, 2, (mapping(),)))

    with pytest.raises(PortForwardError, match="owner"):
        read_desired(paths, expected=selected)
    atomic_write_json(paths.desired, {"schema": 99})
    with pytest.raises(PortForwardError, match="schema"):
        read_desired(paths)


def test_mutation_lock_serializes_concurrent_updates(tmp_path):
    paths = owner_paths(owner(tmp_path), environment(tmp_path))
    entered = threading.Event()
    release = threading.Event()
    order = []

    def first():
        with mutation_lock(paths):
            order.append("first")
            entered.set()
            release.wait(2)

    def second():
        entered.wait(2)
        with mutation_lock(paths):
            order.append("second")

    one = threading.Thread(target=first)
    two = threading.Thread(target=second)
    one.start()
    two.start()
    assert entered.wait(2)
    assert order == ["first"]
    release.set()
    one.join(2)
    two.join(2)
    assert order == ["first", "second"]


def test_proc_start_time_and_lease_reject_reused_pid(tmp_path):
    proc = tmp_path / "proc" / "42"
    proc.mkdir(parents=True)
    fields = ["S", *["0"] * 18, "999", *["0"] * 4]
    (proc / "stat").write_text(f"42 (helper name) {' '.join(fields)}\n")

    assert proc_start_time(42, proc_root=tmp_path / "proc") == 999
    assert lease_is_live(ProcessLease(42, 999), proc_root=tmp_path / "proc")
    assert not lease_is_live(ProcessLease(42, 998), proc_root=tmp_path / "proc")


def test_signal_helper_never_signals_stale_or_reused_pid(tmp_path, monkeypatch):
    env = environment(tmp_path)
    paths = owner_paths(owner(tmp_path), env)
    write_lease(paths, ProcessLease(4242, 100))
    sent = []
    monkeypatch.setattr(ports, "proc_start_time", lambda pid, proc_root=Path("/proc"): 101)

    assert not signal_helper(
        paths,
        signal.SIGTERM,
        dependencies=PortRuntimeDependencies(kill=lambda pid, sig: sent.append((pid, sig))),
    )
    assert sent == []


def test_helper_lock_is_singleton(tmp_path):
    paths = owner_paths(owner(tmp_path), environment(tmp_path))
    first = acquire_helper_lock(paths)
    assert first is not None
    try:
        assert acquire_helper_lock(paths) is None
    finally:
        os.close(first)


def test_forwarding_key_is_one_per_provider_namespace(tmp_path):
    env = environment(tmp_path)
    first = owner(tmp_path, name="one")
    second = PortOwner(first.msb_home, "two", IDENTITY, CREATION)

    assert forwarding_key(first, env) == forwarding_key(second, env)


def test_forwarding_key_authorization_is_idempotent_and_exact(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    key = forwarding_key(selected, env)
    key.private.parent.mkdir(parents=True)
    key.private.write_text("private")
    key.public.write_text("ssh-ed25519 public")
    calls = []

    def run(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    resolved = ensure_forwarding_key(
        selected,
        executable="/usr/bin/msb",
        environment=env,
        dependencies=PortRuntimeDependencies(run=run),
    )

    assert resolved == key
    assert calls[0][0] == (
        "/usr/bin/msb",
        "ssh",
        "authorize",
        "--file",
        str(key.public),
    )
    assert key.private.stat().st_mode & 0o777 == 0o600
    assert key.public.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("retained", ("private", "public"))
def test_forwarding_key_recovers_partial_pair_with_exact_ed25519_generation(
    tmp_path, retained
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    key = forwarding_key(selected, env)
    key.private.parent.mkdir(parents=True)
    (key.private if retained == "private" else key.public).write_text("partial")
    calls = []

    def run(argv, **kwargs):
        calls.append(tuple(argv))
        if argv[0] == "/usr/bin/ssh-keygen":
            key.private.write_text("private")
            key.public.write_text("public")
        return subprocess.CompletedProcess(argv, 0, "", "")

    ensure_forwarding_key(
        selected,
        executable="/usr/bin/msb",
        environment=env,
        dependencies=PortRuntimeDependencies(
            run=run,
            which=lambda name: "/usr/bin/ssh-keygen" if name == "ssh-keygen" else None,
        ),
    )

    assert calls[0] == (
        "/usr/bin/ssh-keygen",
        "-q",
        "-t",
        "ed25519",
        "-N",
        "",
        "-f",
        str(key.private),
    )
    assert key.private.read_text() == "private"
    assert key.public.read_text() == "public"


def test_forwarding_key_generation_is_serialized_by_provider_key_lock(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    key = forwarding_key(selected, env)
    generation_entered = threading.Event()
    release_generation = threading.Event()
    generation_calls = 0
    calls_lock = threading.Lock()

    def run(argv, **kwargs):
        nonlocal generation_calls
        if argv[0] == "/usr/bin/ssh-keygen":
            with calls_lock:
                generation_calls += 1
            generation_entered.set()
            assert release_generation.wait(2)
            key.private.write_text("private")
            key.public.write_text("public")
        return subprocess.CompletedProcess(argv, 0, "", "")

    dependencies = PortRuntimeDependencies(
        run=run,
        which=lambda name: "/usr/bin/ssh-keygen" if name == "ssh-keygen" else None,
    )
    threads = [
        threading.Thread(
            target=ensure_forwarding_key,
            kwargs={
                "owner": selected,
                "executable": "/usr/bin/msb",
                "environment": env,
                "dependencies": dependencies,
            },
        )
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    assert generation_entered.wait(2)
    time.sleep(0.05)
    assert generation_calls == 1
    release_generation.set()
    for thread in threads:
        thread.join(2)

    assert generation_calls == 1


def test_helper_launch_uses_installed_module_and_anonymous_readiness_pipe(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 1, (mapping(),))
    key = ForwardingKey(tmp_path / "key", tmp_path / "key.pub")
    calls = []
    monkeypatch.setattr(ports, "helper_is_live", lambda _paths: False)

    def popen(argv, **kwargs):
        calls.append((tuple(argv), kwargs))
        os.write(kwargs["pass_fds"][0], b"ready\n")
        return FakeChild(argv)

    launch_helper(
        desired,
        paths=paths,
        executable="/usr/bin/msb",
        key=key,
        environment=env,
        dependencies=PortRuntimeDependencies(
            popen=popen,
            which=lambda name: "/usr/bin/ssh" if name == "ssh" else None,
        ),
    )

    argv, kwargs = calls[0]
    assert argv[:3] == (os.sys.executable, "-m", "libresbx.port_forward_helper")
    assert kwargs["start_new_session"] is True
    assert len(kwargs["pass_fds"]) == 1


def test_helper_launch_retries_stale_already_running_handoff(tmp_path, monkeypatch):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 1, (mapping(),))
    key = ForwardingKey(tmp_path / "key", tmp_path / "key.pub")
    responses = iter((b"already-running\n", b"ready\n"))
    launches = []
    monkeypatch.setattr(ports, "helper_is_live", lambda _paths: False)

    def popen(argv, **kwargs):
        launches.append(tuple(argv))
        os.write(kwargs["pass_fds"][0], next(responses))
        return FakeChild(argv)

    launch_helper(
        desired,
        paths=paths,
        executable="/usr/bin/msb",
        key=key,
        environment=env,
        dependencies=PortRuntimeDependencies(
            popen=popen,
            which=lambda name: "/usr/bin/ssh" if name == "ssh" else None,
        ),
    )

    assert len(launches) == 2


def test_empty_desired_set_never_launches_a_helper(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    calls = []
    launch_helper(
        DesiredState(selected, 1, ()),
        paths=owner_paths(selected, env),
        executable="/usr/bin/msb",
        key=ForwardingKey(tmp_path / "key", tmp_path / "key.pub"),
        environment=env,
        dependencies=PortRuntimeDependencies(
            popen=lambda *a, **k: calls.append((a, k)),
        ),
    )
    assert calls == []


def test_ssh_argv_uses_one_child_complete_set_and_safe_absolute_proxy(tmp_path):
    selected = owner(tmp_path, name="box name".replace(" ", "-"))
    desired = DesiredState(
        selected,
        4,
        (
            mapping(3000, 8080),
            mapping(3001, 8081, address="::1", protocol=PortProtocol.TCP6, explicit=True),
        ),
    )
    key = ForwardingKey(tmp_path / "key", tmp_path / "key.pub")

    argv = ssh_forward_argv(
        desired,
        executable="/opt/msb bin/msb",
        ssh_executable="/usr/bin/ssh",
        key=key,
    )

    assert argv[0] == "/usr/bin/ssh"
    assert argv.count("-L") == 2
    assert "127.0.0.1:3000:127.0.0.1:8080" in argv
    assert "[::1]:3001:127.0.0.1:8081" in argv
    assert "BatchMode=yes" in argv
    assert "IdentitiesOnly=yes" in argv
    assert "StrictHostKeyChecking=no" in argv
    assert "UserKnownHostsFile=/dev/null" in argv
    proxy = next(value for value in argv if value.startswith("ProxyCommand="))
    assert proxy == "ProxyCommand='/opt/msb bin/msb' ssh serve box-name --stdio"
    assert argv[-1] == "root@msb-direct-tcpip"


class FakeChild:
    def __init__(self, argv=(), *, pid=777, running=True):
        self.argv = tuple(argv)
        self.pid = pid
        self.running = running
        self.terminated = False

    def poll(self):
        return None if self.running else 1

    def terminate(self):
        self.terminated = True
        self.running = False

    def kill(self):
        self.running = False

    def wait(self, timeout=None):
        self.running = False
        return 0


class BoundListenerChild(FakeChild):
    def __init__(self, listeners, *, pid=777):
        super().__init__(pid=pid)
        self.bound = []
        try:
            for listener in listeners:
                server = socket.socket(listener.family, socket.SOCK_STREAM)
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if listener.family == socket.AF_INET6:
                    server.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                server.bind((listener.address, listener.port))
                server.listen()
                self.bound.append((listener, server))
        except BaseException:
            self.terminate()
            raise

    def round_trip(self, index):
        listener, server = self.bound[index]
        client = socket.create_connection((listener.address, listener.port))
        accepted, _address = server.accept()
        try:
            client.sendall(b"x")
            assert accepted.recv(1) == b"x"
            accepted.sendall(b"y")
            accepted.shutdown(socket.SHUT_WR)
            assert client.recv(1) == b"y"
            assert client.recv(1) == b""
        finally:
            accepted.close()
            client.close()

    def terminate(self):
        for _listener, server in self.bound:
            server.close()
        self.bound.clear()
        super().terminate()


def helper(tmp_path, monkeypatch, desired: DesiredState) -> ForwardingHelper:
    env = environment(tmp_path)
    paths = owner_paths(desired.owner, env)
    write_desired(paths, desired)
    monkeypatch.setattr(ports, "current_process_lease", lambda: ProcessLease(os.getpid(), 1))
    monkeypatch.setattr(helper_module, "current_process_lease", lambda: ProcessLease(os.getpid(), 1))
    return ForwardingHelper(
        paths=paths,
        msb="/usr/bin/msb",
        ssh="/usr/bin/ssh",
        key=ForwardingKey(tmp_path / "key", tmp_path / "key.pub"),
        environment=env,
    )


def test_helper_starts_exactly_one_ssh_child_for_complete_set(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(), mapping(3001, 8081)))
    worker = helper(tmp_path, monkeypatch, desired)
    children = []
    monkeypatch.setattr(
        helper_module.subprocess,
        "Popen",
        lambda argv, **kwargs: children.append(FakeChild(argv)) or children[-1],
    )

    worker._start_ssh(desired)

    assert len(children) == 1
    assert children[0].argv.count("-L") == 2


def test_abrupt_helper_death_terminates_ssh_child_and_releases_listener(
    tmp_path, monkeypatch
):
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    ready = tmp_path / "ssh-ready"
    script = (
        "import pathlib,socket,time;"
        "s=socket.socket();"
        f"s.bind(('127.0.0.1',{port}));"
        "s.listen();"
        f"pathlib.Path({str(ready)!r}).write_text('ready');"
        "time.sleep(60)"
    )
    desired = DesiredState(owner(tmp_path), 1, (mapping(port, 8080),))
    worker = helper(tmp_path, monkeypatch, desired)
    monkeypatch.setattr(
        helper_module,
        "ssh_forward_argv",
        lambda *_args, **_kwargs: (sys.executable, "-c", script),
    )
    read_fd, write_fd = os.pipe()
    helper_pid = os.fork()
    if helper_pid == 0:
        os.close(read_fd)
        try:
            worker._start_ssh(desired)
            assert worker._ssh_child is not None
            os.write(write_fd, str(worker._ssh_child.pid).encode())
            signal.pause()
        finally:
            os._exit(0)
    os.close(write_fd)
    ssh_pid = int(os.read(read_fd, 32).decode())
    os.close(read_fd)
    try:
        deadline = time.monotonic() + 2
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.exists()
        assert not ports.listeners_are_available((Listener("127.0.0.1", port),))

        os.kill(helper_pid, signal.SIGKILL)
        os.waitpid(helper_pid, 0)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if ports.listeners_are_available((Listener("127.0.0.1", port),)):
                break
            time.sleep(0.01)
        assert ports.listeners_are_available((Listener("127.0.0.1", port),))
    finally:
        for pid in (helper_pid, ssh_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            os.waitpid(helper_pid, os.WNOHANG)
        except ChildProcessError:
            pass


def test_helper_waiting_inspection_never_invokes_ssh_serve(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    calls = []
    monkeypatch.setattr(
        helper_module.subprocess,
        "run",
        lambda argv, **kwargs: calls.append(tuple(argv))
        or subprocess.CompletedProcess(
            argv,
            0,
            json.dumps(
                {
                    "status": "Stopped",
                    "config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.identity": IDENTITY,
                            "sbx.creation": CREATION,
                        }
                    },
                }
            ),
            "",
        ),
    )

    assert worker._inspect_owner(desired).state == "waiting"
    assert calls == [("/usr/bin/msb", "inspect", "--format", "json", "box")]
    assert all("serve" not in call for call in calls)


def test_helper_retires_only_after_confirmed_absence(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    responses = iter(
        (
            subprocess.CompletedProcess((), 1, "", "inspect failed"),
            subprocess.CompletedProcess((), 0, "[]", ""),
        )
    )
    monkeypatch.setattr(helper_module.subprocess, "run", lambda *args, **kwargs: next(responses))

    assert worker._inspect_owner(desired).state == "retired"


@pytest.mark.parametrize(
    "inventory",
    ({}, ["box"], [{}], [{"status": "Stopped"}], [{"name": 42}]),
)
def test_helper_treats_malformed_successful_inventory_as_transient(
    tmp_path, monkeypatch, inventory
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    responses = iter(
        (
            subprocess.CompletedProcess((), 1, "", "inspect failed"),
            subprocess.CompletedProcess((), 0, json.dumps(inventory), ""),
        )
    )
    monkeypatch.setattr(helper_module.subprocess, "run", lambda *a, **k: next(responses))

    assert worker._inspect_owner(desired).state == "transient"
    assert read_desired(worker.paths) == desired


def test_helper_preserves_desired_on_transient_provider_failure(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    monkeypatch.setattr(
        helper_module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess((), 1, "", "inspect failed"),
    )

    assert worker._inspect_owner(desired).state == "transient"
    assert read_desired(worker.paths) == desired


def test_helper_detects_replacement_incarnation(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    monkeypatch.setattr(
        helper_module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            (),
            0,
            json.dumps(
                {
                    "status": "Running",
                    "active_config": {
                        "labels": {
                            "sbx.managed": "true",
                            "sbx.identity": IDENTITY,
                            "sbx.creation": "c" * 32,
                        }
                    },
                }
            ),
            "",
        ),
    )

    assert worker._inspect_owner(desired).state == "retired"


@pytest.mark.parametrize(
    "document",
    (
        {"status": "Running"},
        {"status": "Running", "active_config": {"labels": []}},
        {
            "status": "Running",
            "active_config": {
                "labels": {
                    "sbx.managed": "true",
                    "sbx.identity": 42,
                    "sbx.creation": CREATION,
                }
            },
        },
    ),
)
def test_helper_retains_state_on_malformed_successful_inspect(
    tmp_path, monkeypatch, document
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    monkeypatch.setattr(
        helper_module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            (), 0, json.dumps(document), ""
        ),
    )

    assert worker._inspect_owner(desired).state == "transient"
    assert read_desired(worker.paths) == desired


def test_helper_reload_terminates_prior_ssh_child(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    child = FakeChild()
    worker._ssh_child = child

    worker._terminate_ssh()

    assert child.terminated
    assert worker._ssh_child is None


def test_helper_run_reports_waiting_without_starting_ssh(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    starts = []
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("waiting"))
    monkeypatch.setattr(worker, "_start_ssh", lambda current: starts.append(current))
    monkeypatch.setattr(
        worker,
        "_wait_for_change",
        lambda seconds: setattr(worker, "_stop", True),
    )

    assert worker.run() == 0
    status = read_status(worker.paths)
    assert status is not None and status.state is ForwardState.WAITING
    assert starts == []


def test_helper_active_child_stops_when_provider_becomes_stopped(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(), mapping(3001, 8081)))
    worker = helper(tmp_path, monkeypatch, desired)
    clock = [0.0]
    inspections = []
    observations = iter(
        (ProviderObservation("running"), ProviderObservation("waiting", "stopped"))
    )
    child = FakeChild()
    starts = []
    monkeypatch.setattr(helper_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(worker, "_await_ssh_ready", lambda listeners: True)

    def inspect(current):
        inspections.append(clock[0])
        return next(observations)

    def start(current):
        starts.append(current)
        worker._ssh_child = child

    def wait(seconds):
        clock[0] += seconds
        status = read_status(worker.paths)
        if status is not None and status.state is ForwardState.WAITING:
            worker._stop = True

    monkeypatch.setattr(worker, "_inspect_owner", inspect)
    monkeypatch.setattr(worker, "_start_ssh", start)
    monkeypatch.setattr(worker, "_wait_for_change", wait)

    assert worker.run() == 0
    assert inspections == [0.0, helper_module.STOPPED_POLL_SECONDS]
    assert starts == [desired]
    assert child.terminated
    status = read_status(worker.paths)
    assert status is not None and status.state is ForwardState.WAITING
    assert status.ssh_pid is None


def test_helper_active_inspection_rate_is_bounded_per_sandbox(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    clock = [0.0]
    inspections = []
    monkeypatch.setattr(helper_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(worker, "_await_ssh_ready", lambda listeners: True)
    monkeypatch.setattr(
        worker,
        "_start_ssh",
        lambda current: setattr(worker, "_ssh_child", FakeChild()),
    )

    def inspect(current):
        inspections.append(clock[0])
        return ProviderObservation("running")

    def wait(seconds):
        clock[0] += seconds
        if len(inspections) == 3:
            worker._stop = True

    monkeypatch.setattr(worker, "_inspect_owner", inspect)
    monkeypatch.setattr(worker, "_wait_for_change", wait)

    assert worker.run() == 0
    assert inspections == [
        0.0,
        helper_module.STOPPED_POLL_SECONDS,
        helper_module.STOPPED_POLL_SECONDS * 2,
    ]


def test_helper_stopped_state_exits_without_waiting_for_direct_restart(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(), mapping(3001, 8081)))
    worker = helper(tmp_path, monkeypatch, desired)
    observed = []
    starts = []

    def inspect(current):
        observed.append(current)
        return ProviderObservation("waiting", "sandbox is stopped")

    monkeypatch.setattr(worker, "_inspect_owner", inspect)
    monkeypatch.setattr(worker, "_start_ssh", lambda current: starts.append(current))
    monkeypatch.setattr(
        worker,
        "_wait_for_change",
        lambda _seconds: pytest.fail("stopped helper must exit instead of polling"),
    )

    assert worker.run() == 0
    assert observed == [desired]
    assert starts == []
    assert read_desired(worker.paths) == desired
    status = read_status(worker.paths)
    assert status is not None
    assert status.state is ForwardState.WAITING
    assert status.helper_pid is None
    assert status.ssh_pid is None
    assert not worker.paths.lease.exists()


def test_helper_empty_desired_set_performs_no_provider_inspection(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, ())
    worker = helper(tmp_path, monkeypatch, desired)
    inspections = []
    monkeypatch.setattr(
        worker,
        "_inspect_owner",
        lambda current: inspections.append(current) or ProviderObservation("running"),
    )

    assert worker.run() == 0
    assert inspections == []
    assert not worker.paths.lease.exists()


def test_helper_run_reports_exact_listener_conflict_and_retries(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    waits = []
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: False)
    monkeypatch.setattr(
        worker,
        "_wait_for_change",
        lambda seconds: waits.append(seconds) or setattr(worker, "_stop", True),
    )

    assert worker.run() == 0
    status = read_status(worker.paths)
    assert status is not None and status.state is ForwardState.CONFLICT
    assert status.revision == desired.revision
    assert waits == [helper_module.RECONNECT_MAX_SECONDS]
    assert read_desired(worker.paths) == desired


def test_helper_run_restarts_one_complete_ssh_child_after_revision_reload(
    tmp_path, monkeypatch
):
    first = DesiredState(owner(tmp_path), 1, (mapping(),))
    second = DesiredState(first.owner, 2, (mapping(), mapping(3001, 8081)))
    worker = helper(tmp_path, monkeypatch, first)
    children = []
    reload_written = False
    clock = [0.0]
    monkeypatch.setattr(helper_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(worker, "_await_ssh_ready", lambda listeners: True)

    def start(current):
        child = FakeChild(pid=700 + len(children))
        children.append((current.revision, child))
        worker._ssh_child = child

    def wait(seconds):
        nonlocal reload_written
        clock[0] += seconds
        if not reload_written:
            reload_written = True
            write_desired(worker.paths, second)
            worker._reload = True
        elif len(children) == 2:
            worker._stop = True

    monkeypatch.setattr(worker, "_start_ssh", start)
    monkeypatch.setattr(worker, "_wait_for_change", wait)

    assert worker.run() == 0
    assert [revision for revision, _child in children] == [1, 2]
    assert children[0][1].terminated
    assert children[1][1].terminated


def test_helper_reload_after_real_tcp_traffic_rebinds_complete_set(
    tmp_path, monkeypatch
):
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        first_port = candidate.getsockname()[1]
    first = DesiredState(owner(tmp_path), 1, (mapping(first_port, 8080),))
    prior_child = BoundListenerChild(first.mappings[0].listeners, pid=801)
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        second_port = candidate.getsockname()[1]
    second = DesiredState(
        first.owner,
        2,
        (first.mappings[0], mapping(second_port, 8081)),
    )
    worker = helper(tmp_path, monkeypatch, first)
    worker._ssh_child = prior_child
    prior_child.round_trip(0)
    write_desired(worker.paths, second)
    started = []
    reached = []
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))

    def start(current):
        child = BoundListenerChild(
            tuple(
                listener
                for current_mapping in current.mappings
                for listener in current_mapping.listeners
            ),
            pid=802,
        )
        started.append(child)
        worker._ssh_child = child

    def wait(_seconds):
        if started:
            for index in range(len(started[0].bound)):
                started[0].round_trip(index)
                reached.append(index)
        worker._stop = True

    monkeypatch.setattr(worker, "_start_ssh", start)
    monkeypatch.setattr(worker, "_wait_for_change", wait)

    assert worker.run() == 0
    assert prior_child.terminated
    assert reached == [0, 1]
    status = read_status(worker.paths)
    assert status is not None
    assert status.revision == second.revision
    assert status.state is ForwardState.ACTIVE


def test_helper_real_occupied_listener_remains_a_conflict(tmp_path, monkeypatch):
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        host_port = candidate.getsockname()[1]
    desired = DesiredState(owner(tmp_path), 1, (mapping(host_port, 8080),))
    occupied = BoundListenerChild(desired.mappings[0].listeners)
    worker = helper(tmp_path, monkeypatch, desired)
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(
        worker,
        "_wait_for_change",
        lambda seconds: setattr(worker, "_stop", True),
    )

    try:
        assert worker.run() == 0
    finally:
        occupied.terminate()

    status = read_status(worker.paths)
    assert status is not None
    assert status.state is ForwardState.CONFLICT


def test_helper_run_restarts_unchanged_complete_set_after_active_child_exits(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(), mapping(3001, 8081)))
    worker = helper(tmp_path, monkeypatch, desired)
    children = []
    clock = [0.0]
    monkeypatch.setattr(helper_module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(worker, "_await_ssh_ready", lambda listeners: True)

    def start(current):
        child = FakeChild(pid=800 + len(children))
        children.append(child)
        worker._ssh_child = child

    def wait(seconds):
        clock[0] += seconds
        if len(children) == 1 and children[0].running:
            children[0].running = False
        elif len(children) == 2:
            worker._stop = True

    monkeypatch.setattr(worker, "_start_ssh", start)
    monkeypatch.setattr(worker, "_wait_for_change", wait)

    assert worker.run() == 0
    assert len(children) == 2
    assert children[1].terminated
    assert read_desired(worker.paths) == desired


def test_helper_run_retries_conflict_and_becomes_active_when_listener_frees(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    availability = iter((False, True))
    started = []
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(
        helper_module,
        "listeners_are_available",
        lambda listeners: next(availability),
    )
    monkeypatch.setattr(worker, "_await_ssh_ready", lambda listeners: True)

    def start(current):
        started.append(current)
        worker._ssh_child = FakeChild()

    def wait(_seconds):
        if started:
            worker._stop = True

    monkeypatch.setattr(worker, "_start_ssh", start)
    monkeypatch.setattr(worker, "_wait_for_change", wait)

    assert worker.run() == 0
    assert started == [desired]
    status = read_status(worker.paths)
    assert status is not None and status.state is ForwardState.ACTIVE


def test_helper_run_retires_files_and_exits_on_confirmed_replacement(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    write_status(worker.paths, HelperStatus(desired.owner, 1, ForwardState.WAITING))
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("retired"))

    assert worker.run() == 0
    assert read_desired(worker.paths) is None
    assert read_status(worker.paths) is None
    assert not worker.paths.lease.exists()


def test_helper_immediate_non_bind_ssh_failure_is_reconnecting_not_conflict(
    tmp_path, monkeypatch
):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(helper_module.time, "sleep", lambda seconds: None)

    def start(_current):
        worker._ssh_child = FakeChild(running=False)

    monkeypatch.setattr(worker, "_start_ssh", start)
    monkeypatch.setattr(
        worker,
        "_wait_for_change",
        lambda seconds: setattr(worker, "_stop", True),
    )

    assert worker.run() == 0
    status = read_status(worker.paths)
    assert status is not None and status.state is ForwardState.RECONNECTING


def test_helper_readiness_waits_for_all_listeners_before_active(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(), mapping(3001, 8081)))
    worker = helper(tmp_path, monkeypatch, desired)
    child = FakeChild()
    worker._ssh_child = child
    probes = iter((True, True, False, True, False, False))
    clock = iter((0.0, 0.0, 0.1, 0.2, 0.3))
    worker._reload = False
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: next(probes))
    monkeypatch.setattr(helper_module.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(helper_module.time, "sleep", lambda seconds: None)

    assert worker._await_ssh_ready(
        tuple(listener for item in desired.mappings for listener in item.listeners)
    )


def test_helper_readiness_times_out_and_terminates_unready_child(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    child = FakeChild()
    monkeypatch.setattr(worker, "_inspect_owner", lambda current: ProviderObservation("running"))
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(
        worker,
        "_start_ssh",
        lambda current: setattr(worker, "_ssh_child", child),
    )
    monkeypatch.setattr(worker, "_await_ssh_ready", lambda listeners: False)
    monkeypatch.setattr(
        worker,
        "_wait_for_change",
        lambda seconds: setattr(worker, "_stop", True),
    )

    assert worker.run() == 0
    assert child.terminated
    status = read_status(worker.paths)
    assert status is not None and status.state is ForwardState.RECONNECTING


def test_helper_readiness_enforces_five_second_deadline(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    worker._ssh_child = FakeChild()
    worker._reload = False
    clock = iter((0.0, 0.0, helper_module.SSH_READY_TIMEOUT_SECONDS + 0.01))
    monkeypatch.setattr(helper_module, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(helper_module.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(helper_module.time, "sleep", lambda seconds: None)

    assert not worker._await_ssh_ready((desired.mappings[0].listeners[0],))
    assert helper_module.SSH_READY_TIMEOUT_SECONDS == 5.0


def test_helper_readiness_fails_when_ssh_handshake_exits(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    worker._ssh_child = FakeChild(running=False)
    worker._reload = False

    assert not worker._await_ssh_ready((desired.mappings[0].listeners[0],))


@pytest.mark.parametrize("state", tuple(ForwardState))
def test_helper_unchanged_status_is_written_once(tmp_path, monkeypatch, state):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)
    writes = []
    monkeypatch.setattr(
        helper_module,
        "write_status",
        lambda paths, status: writes.append(status.document()),
    )

    worker._write_status(desired, state, "same")
    worker._write_status(desired, state, "same")

    assert len(writes) == 1


def test_helper_status_sanitizes_and_bounds_provider_diagnostic(tmp_path, monkeypatch):
    desired = DesiredState(owner(tmp_path), 1, (mapping(),))
    worker = helper(tmp_path, monkeypatch, desired)

    worker._write_status(desired, ForwardState.RECONNECTING, "bad\x1b[31m\n" + "x" * 5000)

    status = read_status(worker.paths)
    assert status is not None
    assert "\x1b" not in status.diagnostic
    assert "\n" not in status.diagnostic
    assert len(status.diagnostic) == 1024
    assert status.diagnostic.endswith("...")


def test_reconcile_does_nothing_when_desired_is_empty(tmp_path, monkeypatch):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    called = []
    monkeypatch.setattr(ports, "ensure_forwarding_key", lambda *a, **k: called.append("key"))
    monkeypatch.setattr(ports, "launch_helper", lambda *a, **k: called.append("helper"))

    assert not reconcile_owned_ports(
        selected,
        executable="/usr/bin/msb",
        environment=env,
    )
    assert called == []


def test_reconcile_restarts_missing_helper_only_for_retained_mappings(tmp_path, monkeypatch):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 1, (mapping(),))
    write_desired(paths, desired)
    key = ForwardingKey(tmp_path / "key", tmp_path / "key.pub")
    calls = []
    monkeypatch.setattr(ports, "helper_is_live", lambda _paths: False)
    monkeypatch.setattr(ports, "ensure_forwarding_key", lambda *a, **k: key)
    monkeypatch.setattr(ports, "launch_helper", lambda *a, **k: calls.append(k["paths"]))

    assert reconcile_owned_ports(
        selected,
        executable="/usr/bin/msb",
        environment=env,
    )
    assert calls == [paths]


def test_reconcile_replaces_stale_lease_after_abrupt_helper_death(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    write_desired(paths, DesiredState(selected, 1, (mapping(),)))
    write_lease(paths, ProcessLease(999999, 1))
    key = ForwardingKey(tmp_path / "key", tmp_path / "key.pub")
    launched = []
    monkeypatch.setattr(ports, "ensure_forwarding_key", lambda *a, **k: key)
    monkeypatch.setattr(ports, "launch_helper", lambda *a, **k: launched.append(k["paths"]))

    assert reconcile_owned_ports(
        selected,
        executable="/usr/bin/msb",
        environment=env,
    )
    assert launched == [paths]


def test_cleanup_owner_preserves_desired_when_no_cleanup_is_requested(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 1, (mapping(),))
    write_desired(paths, desired)

    assert read_desired(paths) == desired
    assert not helper_is_live(paths)


def test_stopped_cleanup_retires_helper_but_preserves_desired_state(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 3, (mapping(),))
    write_desired(paths, desired)
    lease = ProcessLease(4242, 100)
    write_lease(paths, lease)
    live = [True, True, False]
    signals = []
    monkeypatch.setattr(
        ports,
        "lease_is_live",
        lambda current: live.pop(0) if live else False,
    )

    ports.cleanup_stopped_sandbox(
        selected.sandbox,
        {
            "sbx.managed": "true",
            "sbx.identity": selected.identity,
            "sbx.creation": selected.creation,
        },
        environment=env,
        dependencies=PortRuntimeDependencies(
            kill=lambda pid, sig: signals.append((pid, sig)),
            sleep=lambda _seconds: None,
        ),
    )

    assert signals == [(lease.pid, signal.SIGTERM)]
    assert read_desired(paths) == desired
    status = read_status(paths)
    assert status == HelperStatus(
        selected,
        desired.revision,
        ForwardState.WAITING,
        "sandbox is stopped",
    )
    assert not paths.lease.exists()


def test_cleanup_owner_removes_recoverable_state_only_on_explicit_cleanup(tmp_path, monkeypatch):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    write_desired(paths, DesiredState(selected, 1, (mapping(),)))
    monkeypatch.setattr(ports, "signal_helper", lambda *a, **k: False)

    cleanup_owner_state(selected, environment=env)

    assert read_desired(paths) is None


def test_ports_selector_omission_requires_exactly_one_local_sandbox(tmp_path):
    cwd = str(tmp_path.resolve())
    local = SandboxRecord("local", cwd)
    global_record = SandboxRecord("global", "/elsewhere")

    assert resolve_ports_sandbox((local, global_record), None, current_directory=cwd) is local
    with pytest.raises(SandboxResolutionError):
        resolve_ports_sandbox((global_record,), None, current_directory=cwd)
    with pytest.raises(SandboxResolutionError):
        resolve_ports_sandbox(
            (local, SandboxRecord("local-two", cwd)),
            None,
            current_directory=cwd,
        )


def test_ports_selector_is_strictly_local_first_then_global(tmp_path):
    cwd = str(tmp_path.resolve())
    local_one = SandboxRecord("project-one", cwd)
    local_two = SandboxRecord("project-two", cwd)
    global_exact = SandboxRecord("project", "/elsewhere")

    with pytest.raises(SandboxResolutionError) as captured:
        resolve_ports_sandbox(
            (local_one, local_two, global_exact),
            "project",
            current_directory=cwd,
            directory_exists=lambda _path: False,
        )
    assert captured.value.candidates == ("project-one", "project-two")
    assert (
        resolve_ports_sandbox(
            (global_exact,),
            "project",
            current_directory=cwd,
            directory_exists=lambda _path: False,
        )
        is global_exact
    )


def test_ports_selector_directory_is_singular_and_root_is_invalid(tmp_path):
    cwd = str(tmp_path.resolve())
    first = SandboxRecord("one", cwd)
    second = SandboxRecord("two", cwd)
    with pytest.raises(SandboxResolutionError):
        resolve_ports_sandbox((first, second), cwd, current_directory=cwd)
    with pytest.raises(SandboxResolutionError) as captured:
        resolve_ports_sandbox((first,), "/", current_directory=cwd)
    assert captured.value.reason.value == "invalid"


def provider_run_for_owner(
    selected: PortOwner, *, status: str | None = "Running"
):
    labels = {
        "sbx.managed": "true",
        "sbx.identity": selected.identity,
        "sbx.creation": selected.creation,
        "sbx.host-cwd": "/project",
    }

    def run(argv, **kwargs):
        if tuple(argv[1:4]) == ("list", "--format", "json"):
            return subprocess.CompletedProcess(argv, 0, json.dumps([{"name": selected.sandbox}]), "")
        if tuple(argv[1:4]) == ("inspect", "--format", "json"):
            config = (
                "config"
                if status in {"Stopped", "Crashed"}
                else "active_config"
            )
            return subprocess.CompletedProcess(
                argv,
                0,
                json.dumps({"status": status, config: {"labels": labels}}),
                "",
            )
        raise AssertionError(tuple(argv))

    return run


def provider_dependencies(selected: PortOwner, *, status: str = "Running"):
    run = provider_run_for_owner(selected, status=status)
    return PortRuntimeDependencies(
        run=run,
        resolve_sandbox=lambda selector, cwd: microsandbox_backend.resolve_port_sandbox(
            selector,
            run=run,
            executable="/usr/bin/msb",
            environment={},
            current_directory=cwd,
        ),
    )


def test_select_port_owner_uses_managed_inventory_and_status(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)

    observed, status = select_port_owner(
        "box",
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected),
    )

    assert observed == selected
    assert status == "Running"


def test_exact_port_selector_inspects_only_selected_sandbox(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    calls = []
    labels = {
        "sbx.managed": "true",
        "sbx.identity": selected.identity,
        "sbx.creation": selected.creation,
    }

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            output = json.dumps(
                []
                if "--label" in argv
                else [
                    {"name": "box-other"},
                    {"name": selected.sandbox},
                    {"name": "third"},
                ]
            )
        elif argv[1] == "inspect":
            assert argv[-1] == selected.sandbox
            output = json.dumps(
                {"status": "Running", "active_config": {"labels": labels}}
            )
        else:
            raise AssertionError(tuple(argv))
        return subprocess.CompletedProcess(argv, 0, output, "")

    dependencies = PortRuntimeDependencies(
        run=run,
        resolve_sandbox=lambda selector, cwd: microsandbox_backend.resolve_port_sandbox(
            selector,
            run=run,
            executable="/usr/bin/msb",
            environment=env,
            current_directory=cwd,
        ),
    )

    observed, _status = select_port_owner(
        "box",
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=dependencies,
    )

    assert observed == selected
    assert calls == [
        (
            "/usr/bin/msb",
            "list",
            "--format",
            "json",
            "--label",
            "sbx.managed=true",
            "--label",
            "sbx.host-cwd=/project",
        ),
        ("/usr/bin/msb", "list", "--format", "json"),
        ("/usr/bin/msb", "inspect", "--format", "json", "box"),
    ]


def test_omitted_port_selector_uses_filtered_local_inventory(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    calls = []
    labels = {
        "sbx.managed": "true",
        "sbx.identity": selected.identity,
        "sbx.creation": selected.creation,
    }

    def run(argv, **_kwargs):
        calls.append(tuple(argv))
        if argv[1] == "list":
            assert argv[4:] == (
                "--label",
                "sbx.managed=true",
                "--label",
                "sbx.host-cwd=/project",
            )
            output = json.dumps([{"name": selected.sandbox}])
        else:
            output = json.dumps(
                {"status": "Running", "active_config": {"labels": labels}}
            )
        return subprocess.CompletedProcess(argv, 0, output, "")

    dependencies = PortRuntimeDependencies(
        run=run,
        resolve_sandbox=lambda selector, cwd: microsandbox_backend.resolve_port_sandbox(
            selector,
            run=run,
            executable="/usr/bin/msb",
            environment=env,
            current_directory=cwd,
        ),
    )

    observed, _status = select_port_owner(
        None,
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=dependencies,
    )

    assert observed == selected
    assert len(calls) == 2
    assert calls[-1] == ("/usr/bin/msb", "inspect", "--format", "json", "box")


def test_ports_publish_is_idempotent_and_first_mapping_launches_one_helper(
    tmp_path, monkeypatch, capsys
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    launched = []
    monkeypatch.setattr(ports, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *a, **k: ForwardingKey(tmp_path / "key", tmp_path / "key.pub"),
    )
    monkeypatch.setattr(
        ports,
        "launch_helper",
        lambda desired, **kwargs: launched.append(desired),
    )
    monkeypatch.setattr(ports, "helper_is_live", lambda paths: bool(launched))
    monkeypatch.setattr(
        ports,
        "wait_for_revision",
        lambda paths, owner, revision, **kwargs: HelperStatus(
            owner, revision, ForwardState.ACTIVE
        ),
    )
    dependencies = provider_dependencies(selected)

    assert execute_ports_command(
        PortCommand("box", publish=("3000:8080/tcp4",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=dependencies,
    ) == 0
    assert execute_ports_command(
        PortCommand("box", publish=("3000:8080/tcp4",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected, status="Stopped"),
    ) == 0

    assert len(launched) == 1
    assert launched[0].revision == 1
    assert read_desired(owner_paths(selected, env)).revision == 1
    assert "3000:8080/tcp4" in capsys.readouterr().out


def test_publish_revalidates_owner_after_cleanup_wins_mutation_lock(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    inspections = 0
    cleanup_completed = False
    key_work = []
    helper_work = []
    write_desired(paths, DesiredState(selected, 1, (mapping(3001, 8081),)))

    def run(argv, **kwargs):
        nonlocal inspections
        if tuple(argv[1:]) == ("list", "--format", "json"):
            return subprocess.CompletedProcess(
                argv, 0, json.dumps([{"name": selected.sandbox}]), ""
            )
        if tuple(argv[1:4]) == ("inspect", "--format", "json"):
            inspections += 1
            if not cleanup_completed:
                return provider_run_for_owner(selected)(argv, **kwargs)
            return subprocess.CompletedProcess(argv, 1, "", "sandbox missing")
        raise AssertionError(tuple(argv))

    @contextmanager
    def lock_after_cleanup(target):
        nonlocal cleanup_completed
        with mutation_lock(target):
            paths.desired.unlink()
            cleanup_completed = True
            yield

    monkeypatch.setattr(ports, "mutation_lock", lock_after_cleanup)

    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *args, **kwargs: key_work.append("key"),
    )
    monkeypatch.setattr(
        ports,
        "launch_helper",
        lambda *args, **kwargs: helper_work.append("helper"),
    )

    with pytest.raises(InfrastructureFailure, match="inspect sandbox"):
        execute_ports_command(
            PortCommand("box", publish=("3000:8080/tcp4",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=PortRuntimeDependencies(
                run=run,
                resolve_sandbox=lambda _selector, _cwd: selected.sandbox,
            ),
        )

    assert inspections == 2
    assert cleanup_completed
    assert read_desired(paths) is None
    assert key_work == []
    assert helper_work == []
    assert not helper_is_live(paths)


def test_oversized_selector_is_a_normal_ports_failure(tmp_path):
    selected = owner(tmp_path)

    with pytest.raises(InfrastructureFailure, match="sandbox selector"):
        execute_ports_command(
            PortCommand("x" * 5000, publish=("3000:8080/tcp4",)),
            executable="/usr/bin/msb",
            environment=environment(tmp_path),
            current_directory="/project",
            dependencies=provider_dependencies(selected),
        )


@pytest.mark.parametrize("stored_dual_stack", (False, True))
def test_default_tcp_identity_survives_loopback_family_availability_change(
    tmp_path, monkeypatch, capsys, stored_dual_stack
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    listeners = (Listener("127.0.0.1", 3000),)
    if stored_dual_stack:
        listeners += (Listener("::1", 3000),)
    retained = PortMapping(listeners, 8080, PortProtocol.TCP, False)
    write_desired(paths, DesiredState(selected, 4, (retained,)))
    monkeypatch.setattr(ports, "ipv6_loopback_available", lambda: not stored_dual_stack)
    monkeypatch.setattr(ports, "reconcile_owned_ports", lambda *a, **k: True)

    execute_ports_command(
        PortCommand("box", publish=("3000:8080/tcp",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected),
    )

    assert read_desired(paths) == DesiredState(selected, 4, (retained,))
    capsys.readouterr()

    monkeypatch.setattr(ports, "lease_is_live", lambda lease: False)
    execute_ports_command(
        PortCommand("box", unpublish=("3000:8080/tcp",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected),
    )

    assert read_desired(paths) is None
    capsys.readouterr()


def test_wildcard_overlap_is_rejected_before_missing_helper_or_key_work(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    wildcard = mapping(
        address="0.0.0.0",
        protocol=PortProtocol.TCP4,
        explicit=True,
    )
    write_desired(paths, DesiredState(selected, 1, (wildcard,)))
    called = []
    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *a, **k: called.append("key"),
    )

    with pytest.raises(Exception, match="conflicts"):
        execute_ports_command(
            PortCommand("box", publish=("127.0.0.1:3000:9090/tcp4",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=provider_dependencies(selected, status="Stopped"),
        )

    assert called == []
    assert read_desired(paths) == DesiredState(selected, 1, (wildcard,))


def test_publish_rolls_back_failed_set_update(tmp_path, monkeypatch):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    prior = DesiredState(selected, 1, (mapping(),))
    write_desired(paths, prior)
    monkeypatch.setattr(ports, "listeners_are_available", lambda listeners: True)
    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *a, **k: ForwardingKey(tmp_path / "key", tmp_path / "key.pub"),
    )
    monkeypatch.setattr(ports, "launch_helper", lambda *a, **k: None)
    monkeypatch.setattr(ports, "signal_helper", lambda *a, **k: True)

    def fail_revision(*args, **kwargs):
        raise PortForwardError("could not bind")

    monkeypatch.setattr(ports, "wait_for_revision", fail_revision)

    with pytest.raises(Exception, match="could not bind"):
        execute_ports_command(
            PortCommand("box", publish=("3001:8081/tcp4",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=provider_dependencies(selected),
        )

    restored = read_desired(paths)
    assert restored is not None
    assert restored.mappings == prior.mappings
    assert restored.revision == 3


@pytest.mark.parametrize(
    ("command", "revision", "previous_mappings"),
    (
        (
            PortCommand("box", publish=("3000:8080/tcp4",)),
            None,
            (),
        ),
        (
            PortCommand("box", publish=("3002:8082/tcp4",)),
            4,
            (mapping(),),
        ),
        (
            PortCommand("box", unpublish=("3000:8080/tcp4",)),
            7,
            (
                mapping(protocol=PortProtocol.TCP4),
                mapping(3001, 8081, protocol=PortProtocol.TCP4),
            ),
        ),
    ),
)
def test_key_failure_preserves_exact_previous_desired_state(
    tmp_path, monkeypatch, command, revision, previous_mappings
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    previous = (
        None
        if revision is None
        else DesiredState(selected, revision, previous_mappings)
    )
    prior_status = (
        None
        if previous is None
        else HelperStatus(selected, previous.revision, ForwardState.RECONNECTING)
    )
    if previous is not None and prior_status is not None:
        write_desired(paths, previous)
        write_status(paths, prior_status)

    def fail_key(*_args, **_kwargs):
        raise PortForwardError("key failed")

    monkeypatch.setattr(ports, "listeners_are_available", lambda _listeners: True)
    monkeypatch.setattr(ports, "ensure_forwarding_key", fail_key)
    monkeypatch.setattr(
        ports,
        "launch_helper",
        lambda *a, **k: pytest.fail("key failure must precede helper launch"),
    )

    with pytest.raises(InfrastructureFailure, match="key failed"):
        execute_ports_command(
            command,
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=provider_dependencies(selected),
        )

    assert read_desired(paths) == previous
    assert read_status(paths) == prior_status


@pytest.mark.parametrize("provider_status", (None, "Starting"))
def test_uncertain_provider_status_preserves_live_forwarding_state(
    tmp_path, monkeypatch, capsys, provider_status
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    previous = DesiredState(selected, 5, (mapping(),))
    prior_status = HelperStatus(selected, 5, ForwardState.RECONNECTING, "retrying")
    lease = ProcessLease(4242, 100)
    write_desired(paths, previous)
    write_status(paths, prior_status)
    write_lease(paths, lease)
    monkeypatch.setattr(
        ports,
        "reconcile_owned_ports",
        lambda *a, **k: pytest.fail("uncertain state must not reconcile"),
    )
    monkeypatch.setattr(
        ports,
        "_retire_stopped_state_locked",
        lambda *a, **k: pytest.fail("uncertain state must not retire a helper"),
    )
    dependencies = provider_dependencies(selected, status=provider_status)

    execute_ports_command(
        PortCommand("box", json_output=True),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=dependencies,
    )
    assert json.loads(capsys.readouterr().out)[0]["state"] == "reconnecting"

    with pytest.raises(InfrastructureFailure, match="not stable"):
        execute_ports_command(
            PortCommand("box", publish=("3001:8081/tcp4",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=dependencies,
        )

    assert read_desired(paths) == previous
    assert read_status(paths) == prior_status
    assert ports.read_lease(paths) == lease


def test_initial_publish_requires_running_sandbox_before_key_or_state(tmp_path, monkeypatch):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    called = []
    monkeypatch.setattr(ports, "ensure_forwarding_key", lambda *a, **k: called.append("key"))

    with pytest.raises(Exception, match="must be running"):
        execute_ports_command(
            PortCommand("box", publish=("3000:8080/tcp4",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=provider_dependencies(selected, status="Stopped"),
        )

    assert called == []
    assert read_desired(owner_paths(selected, env)) is None


def test_stopped_publish_updates_waiting_desired_state_without_helper(
    tmp_path, monkeypatch, capsys
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    first = mapping(protocol=PortProtocol.TCP4)
    write_desired(paths, DesiredState(selected, 4, (first,)))
    write_status(paths, HelperStatus(selected, 4, ForwardState.WAITING))
    monkeypatch.setattr(
        ports,
        "listeners_are_available",
        lambda _listeners: pytest.fail(
            "stopped publish must defer listener binding until restart"
        ),
    )
    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *a, **k: pytest.fail("stopped publish must not authorize a key"),
    )
    monkeypatch.setattr(
        ports,
        "launch_helper",
        lambda *a, **k: pytest.fail("stopped publish must not launch a helper"),
    )
    monkeypatch.setattr(
        ports,
        "wait_for_revision",
        lambda *a, **k: pytest.fail("stopped publish must not wait for a helper"),
    )

    assert execute_ports_command(
        PortCommand("box", publish=("3001:8081/tcp4",), json_output=True),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected, status="Stopped"),
    ) == 0

    retained = read_desired(paths)
    assert retained is not None
    assert retained.revision == 5
    assert retained.mappings == (first, mapping(3001, 8081, protocol=PortProtocol.TCP4))
    status = read_status(paths)
    assert status == HelperStatus(
        selected, retained.revision, ForwardState.WAITING, "sandbox is stopped"
    )
    assert {item["state"] for item in json.loads(capsys.readouterr().out)} == {
        "waiting"
    }


def test_stopped_unpublish_updates_waiting_desired_state_without_helper(
    tmp_path, monkeypatch, capsys
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    first = mapping(protocol=PortProtocol.TCP4)
    second = mapping(3001, 8081, protocol=PortProtocol.TCP4)
    write_desired(paths, DesiredState(selected, 7, (first, second)))
    write_status(paths, HelperStatus(selected, 7, ForwardState.WAITING))
    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *a, **k: pytest.fail("stopped unpublish must not authorize a key"),
    )
    monkeypatch.setattr(
        ports,
        "launch_helper",
        lambda *a, **k: pytest.fail("stopped unpublish must not launch a helper"),
    )
    monkeypatch.setattr(
        ports,
        "wait_for_revision",
        lambda *a, **k: pytest.fail("stopped unpublish must not wait for a helper"),
    )

    assert execute_ports_command(
        PortCommand("box", unpublish=("8080",), json_output=True),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected, status="Stopped"),
    ) == 0

    retained = read_desired(paths)
    assert retained == DesiredState(selected, 8, (second,))
    assert read_status(paths) == HelperStatus(
        selected, retained.revision, ForwardState.WAITING, "sandbox is stopped"
    )
    assert json.loads(capsys.readouterr().out)[0]["state"] == "waiting"


def test_guest_port_unpublish_requires_host_port_only_when_ambiguous(tmp_path):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    first = mapping(3000, 8080, protocol=PortProtocol.TCP4)
    second = mapping(3001, 8080, protocol=PortProtocol.TCP4)
    previous = DesiredState(selected, 7, (first, second))
    write_desired(paths, previous)

    with pytest.raises(InfrastructureFailure) as caught:
        execute_ports_command(
            PortCommand("box", unpublish=("8080",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=provider_dependencies(selected, status="Stopped"),
        )

    assert str(caught.value) == (
        "port mapping '8080' matches multiple published mappings; "
        "use one of: 3000:8080/tcp4, 3001:8080/tcp4"
    )
    assert read_desired(paths) == previous


def test_guest_port_protocol_disambiguates_unpublish(tmp_path, capsys):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    tcp4 = mapping(3000, 8080, protocol=PortProtocol.TCP4)
    tcp6 = mapping(
        3001,
        8080,
        address="::1",
        protocol=PortProtocol.TCP6,
    )
    write_desired(paths, DesiredState(selected, 7, (tcp4, tcp6)))

    execute_ports_command(
        PortCommand("box", unpublish=("8080/tcp4",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected, status="Stopped"),
    )

    retained = read_desired(paths)
    assert retained == DesiredState(selected, 8, (tcp6,))
    capsys.readouterr()


def test_last_unpublish_stops_helper_and_removes_forwarding_state(
    tmp_path, monkeypatch, capsys
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    write_desired(
        paths,
        DesiredState(
            selected,
            1,
            (mapping(protocol=PortProtocol.TCP4),),
        ),
    )
    stopped = []
    lease = ProcessLease(4242, 100)
    write_lease(paths, lease)
    live = [True, True, False]
    monkeypatch.setattr(
        ports,
        "lease_is_live",
        lambda current: live.pop(0) if live else False,
    )

    assert execute_ports_command(
        PortCommand("box", unpublish=("3000:8080/tcp4",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=PortRuntimeDependencies(
            run=provider_run_for_owner(selected),
            kill=lambda pid, sig: stopped.append((pid, sig)),
            sleep=lambda seconds: None,
            resolve_sandbox=lambda _selector, _cwd: selected.sandbox,
        ),
    ) == 0

    assert stopped == [(lease.pid, signal.SIGTERM)]
    assert read_desired(paths) is None
    assert capsys.readouterr().out == ""


def test_zero_mapping_cleanup_waits_then_kills_verified_slow_helper(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    write_desired(paths, DesiredState(selected, 2, ()))
    lease = ProcessLease(4242, 100)
    write_lease(paths, lease)
    live = True
    clock = 0.0
    signals = []

    def lease_live(current):
        return live and current == lease

    def monotonic():
        return clock

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def kill(pid, sig):
        nonlocal live
        signals.append((pid, sig))
        if sig == signal.SIGKILL:
            live = False

    monkeypatch.setattr(ports, "lease_is_live", lease_live)

    cleanup_owner_state(
        selected,
        environment=env,
        dependencies=PortRuntimeDependencies(
            monotonic=monotonic,
            sleep=sleep,
            kill=kill,
        ),
    )

    assert signals == [
        (lease.pid, signal.SIGTERM),
        (-lease.pid, signal.SIGKILL),
    ]
    assert read_desired(paths) is None
    assert not paths.lease.exists()


def test_successful_removal_cleanup_waits_for_inflight_port_mutation(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    entered = threading.Event()
    release = threading.Event()
    cleanup_finished = threading.Event()

    def mutate():
        with mutation_lock(paths):
            write_desired(paths, DesiredState(selected, 1, (mapping(),)))
            entered.set()
            assert release.wait(2)

    def remove():
        ports.cleanup_removed_sandbox(
            selected.sandbox,
            {
                "sbx.managed": "true",
                "sbx.identity": selected.identity,
                "sbx.creation": selected.creation,
            },
            environment=env,
        )
        cleanup_finished.set()

    monkeypatch.setattr(ports, "lease_is_live", lambda lease: False)
    mutation = threading.Thread(target=mutate)
    removal = threading.Thread(target=remove)
    mutation.start()
    assert entered.wait(2)
    removal.start()
    time.sleep(0.05)
    assert not cleanup_finished.is_set()
    release.set()
    mutation.join(2)
    removal.join(2)

    assert cleanup_finished.is_set()
    assert read_desired(paths) is None
    assert not helper_is_live(paths)


@pytest.mark.parametrize(
    "settled_state",
    (ForwardState.ACTIVE, ForwardState.CONFLICT, ForwardState.WAITING),
)
def test_wait_for_revision_skips_reconnecting_until_final_state(
    tmp_path, monkeypatch, settled_state
):
    selected = owner(tmp_path)
    paths = owner_paths(selected, environment(tmp_path))
    statuses = [
        HelperStatus(selected, 5, ForwardState.RECONNECTING),
        HelperStatus(selected, 5, settled_state),
    ]
    clock = 0.0

    def monotonic():
        return clock

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    monkeypatch.setattr(ports, "read_status", lambda *a, **k: statuses.pop(0))
    monkeypatch.setattr(ports, "helper_is_live", lambda _paths: True)

    status = wait_for_revision(
        paths,
        selected,
        5,
        require_active=False,
        require_settled=True,
        dependencies=PortRuntimeDependencies(monotonic=monotonic, sleep=sleep),
    )

    assert status.state is settled_state
    assert statuses == []


@pytest.mark.parametrize("initial_state", tuple(ForwardState))
def test_exact_unpublish_applies_complete_set_then_prints_final_state(
    tmp_path, monkeypatch, capsys, initial_state
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    first = mapping(protocol=PortProtocol.TCP4)
    second = mapping(3001, 8081, protocol=PortProtocol.TCP4)
    write_desired(paths, DesiredState(selected, 4, (first, second)))
    write_status(paths, HelperStatus(selected, 4, initial_state))
    applied = []
    monkeypatch.setattr(ports, "helper_is_live", lambda _paths: True)
    monkeypatch.setattr(
        ports,
        "ensure_forwarding_key",
        lambda *a, **k: pytest.fail("live helper must not reauthorize its key"),
    )
    monkeypatch.setattr(
        ports,
        "launch_helper",
        lambda desired, **kwargs: applied.append(desired),
    )

    def settle(_paths, selected_owner, revision, **kwargs):
        assert kwargs["require_active"] is False
        assert kwargs["require_settled"] is True
        return HelperStatus(selected_owner, revision, ForwardState.ACTIVE)

    monkeypatch.setattr(ports, "wait_for_revision", settle)

    execute_ports_command(
        PortCommand("box", unpublish=("3000:8080/tcp4",)),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected),
    )

    retained = read_desired(paths)
    assert retained is not None
    assert retained.revision == 5
    assert retained.mappings == (second,)
    assert applied[0].mappings == (second,)
    assert capsys.readouterr().out.endswith("\tactive\n")


def test_failed_unpublish_set_update_restores_prior_complete_set(
    tmp_path, monkeypatch
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    first = mapping(protocol=PortProtocol.TCP4)
    second = mapping(3001, 8081, protocol=PortProtocol.TCP4)
    previous = DesiredState(selected, 2, (first, second))
    write_desired(paths, previous)
    monkeypatch.setattr(ports, "helper_is_live", lambda _paths: True)
    monkeypatch.setattr(ports, "launch_helper", lambda *a, **k: None)
    monkeypatch.setattr(ports, "signal_helper", lambda *a, **k: True)
    calls = 0

    def wait(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise PortForwardError("reload failed")
        return HelperStatus(selected, args[2], ForwardState.ACTIVE)

    monkeypatch.setattr(ports, "wait_for_revision", wait)

    with pytest.raises(Exception, match="reload failed"):
        execute_ports_command(
            PortCommand("box", unpublish=("3000:8080/tcp4",)),
            executable="/usr/bin/msb",
            environment=env,
            current_directory="/project",
            dependencies=provider_dependencies(selected),
        )

    restored = read_desired(paths)
    assert restored is not None
    assert restored.revision == 4
    assert restored.mappings == previous.mappings


def test_empty_list_performs_no_key_helper_or_forwarding_reconciliation(
    tmp_path, monkeypatch, capsys
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    called = []
    monkeypatch.setattr(ports, "ensure_forwarding_key", lambda *a, **k: called.append("key"))
    monkeypatch.setattr(ports, "launch_helper", lambda *a, **k: called.append("helper"))
    monkeypatch.setattr(ports, "reconcile_owned_ports", lambda *a, **k: called.append("reconcile"))

    assert execute_ports_command(
        PortCommand("box", json_output=True),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected),
    ) == 0
    assert called == []
    assert json.loads(capsys.readouterr().out) == []


def test_list_json_is_deterministic_and_exposes_logical_listeners(
    tmp_path, monkeypatch, capsys
):
    env = environment(tmp_path)
    selected = owner(tmp_path)
    paths = owner_paths(selected, env)
    desired = DesiredState(selected, 7, (mapping(),))
    write_desired(paths, desired)
    write_status(paths, HelperStatus(selected, 7, ForwardState.WAITING))
    monkeypatch.setattr(
        ports,
        "reconcile_owned_ports",
        lambda *a, **k: pytest.fail("stopped list must not launch reconciliation"),
    )

    execute_ports_command(
        PortCommand("box", json_output=True),
        executable="/usr/bin/msb",
        environment=env,
        current_directory="/project",
        dependencies=provider_dependencies(selected, status="Stopped"),
    )

    assert json.loads(capsys.readouterr().out) == [
        {
            "host_port": 3000,
            "listeners": [{"address": "127.0.0.1", "port": 3000}],
            "protocol": "tcp",
            "sandbox_port": 8080,
            "state": "waiting",
        }
    ]


def test_mixed_publish_and_unpublish_fails_before_provider_or_mutation(tmp_path):
    called = []
    with pytest.raises(Exception, match="cannot be used together"):
        execute_ports_command(
            PortCommand("box", publish=("8080",), unpublish=("3000:8080",)),
            executable="/usr/bin/msb",
            environment=environment(tmp_path),
            current_directory="/project",
            dependencies=PortRuntimeDependencies(
                run=lambda *a, **k: called.append("provider")
            ),
        )
    assert called == []


def test_helper_lifecycle_constants_enforce_settled_bounds():
    assert helper_module.STOPPED_POLL_SECONDS >= 2.0
    assert helper_module.RECONNECT_MIN_SECONDS == 0.25
    assert helper_module.RECONNECT_MAX_SECONDS <= 2.0
    assert helper_module.PROVIDER_TIMEOUT_SECONDS <= 5.0


def test_port_inspection_bounds_provider_errors_before_display():
    def run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, "", "bad\x1b\r\n" + "x" * 2048)

    with pytest.raises(PortForwardError) as caught:
        ports._provider_document(run, ("msb", "inspect"), {}, "inspect sandbox")
    message = str(caught.value)
    assert message.startswith("could not inspect sandbox: bad???")
    assert message.endswith("...")
    assert len(message) == len("could not inspect sandbox: ") + 1024
