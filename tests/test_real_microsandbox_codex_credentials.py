"""Synthetic-only real Microsandbox credential-boundary proofs."""

from __future__ import annotations

import http.client
import http.server
import json
import os
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path

import pytest


_OPT_IN = "LIBRESBX_REAL_MSB_CODEX_SYNTHETIC"
_MSB_OVERRIDE = "LIBRESBX_TEST_MSB"
_MSB_VERSION = "msb 0.6.6"
_PATH_DISCOVERED_MSB = shutil.which("msb")
_SECRET_NAME = "LIBRESBX_SYNTHETIC_SECRET"
_PLACEHOLDER = f"$MSB_{_SECRET_NAME}"
_ALLOWED_HOST = "host.microsandbox.internal"
_ATTACKER_HOST = "attacker.synthetic.invalid"
_REBIND_HOST = "rebind.synthetic.invalid"
_IMAGE = "python:3.12-alpine"
_COMMAND_TIMEOUT = 120.0
_CREATE_TIMEOUT = 10 * 60.0
_FORBIDDEN_CHILD_VARIABLES = frozenset(
    {
        "OPENAI_API_KEY",
        "OPENAI_ADMIN_KEY",
        "OPENAI_API_TOKEN",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
        "OPENAI_BASE_URL",
        "AZURE_OPENAI_API_KEY",
        "CODEX_API_KEY",
        "CODEX_AUTH_TOKEN",
        "CODEX_PROFILE",
    }
)


@dataclass(frozen=True)
class _CapturedRequest:
    server: str
    connection: int
    path: str
    proof: str | None


class _CaptureLog:
    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._next_connection = 1
        self._connections: dict[int, int] = {}
        self._requests: list[_CapturedRequest] = []

    def connection_id(self, connection: socket.socket) -> int:
        identity = id(connection)
        with self._condition:
            observed = self._connections.get(identity)
            if observed is None:
                observed = self._next_connection
                self._next_connection += 1
                self._connections[identity] = observed
            return observed

    def record(self, request: _CapturedRequest) -> None:
        with self._condition:
            self._requests.append(request)
            self._condition.notify_all()

    def wait_for_path(self, path: str, timeout: float = 30.0) -> _CapturedRequest:
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for request in self._requests:
                    if request.path == path:
                        return request
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    pytest.fail(f"capture endpoint did not observe {path!r}")
                self._condition.wait(remaining)

    def requests(self) -> tuple[_CapturedRequest, ...]:
        with self._condition:
            return tuple(self._requests)


def _capture_handler(
    log: _CaptureLog,
    server_name: str,
    redirect_port: int | None,
) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self) -> None:
            proof = self.headers.get("X-LibreSBX-Synthetic")
            log.record(
                _CapturedRequest(
                    server=server_name,
                    connection=log.connection_id(self.connection),
                    path=self.path,
                    proof=proof,
                )
            )
            if self.path == "/redirect":
                assert redirect_port is not None
                self.send_response(302)
                self.send_header(
                    "Location",
                    f"https://{_ATTACKER_HOST}:{redirect_port}/hostile/redirect",
                )
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            payload = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, _format: str, *_arguments: object) -> None:
            return

    return Handler


class _TlsCapture:
    def __init__(
        self,
        *,
        log: _CaptureLog,
        name: str,
        certificate: Path,
        private_key: Path,
        redirect_port: int | None = None,
    ) -> None:
        handler = _capture_handler(log, name, redirect_port)
        self._server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), handler)
        self._server.daemon_threads = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, private_key)
        self._server.socket = context.wrap_socket(
            self._server.socket,
            server_side=True,
        )
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name=f"lbx-synthetic-{name}",
            daemon=True,
        )

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)
        if self._thread.is_alive():
            pytest.fail("local synthetic capture server did not stop")


class _DnsCapture:
    def __init__(self, answer: str) -> None:
        self._answer = socket.inet_aton(answer)
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.settimeout(0.2)
        self._stop = threading.Event()
        self._queries = 0
        self._thread = threading.Thread(
            target=self._serve,
            name="lbx-synthetic-dns",
            daemon=True,
        )

    @property
    def port(self) -> int:
        return int(self._socket.getsockname()[1])

    @property
    def queries(self) -> int:
        return self._queries

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)
        self._socket.close()
        if self._thread.is_alive():
            pytest.fail("local synthetic DNS server did not stop")

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                query, address = self._socket.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            question_end = _dns_question_end(query)
            if question_end is None:
                continue
            self._queries += 1
            response = (
                query[:2]
                + b"\x81\x80"
                + b"\x00\x01\x00\x01\x00\x00\x00\x00"
                + query[12:question_end]
                + b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x00\x00\x04"
                + self._answer
            )
            self._socket.sendto(response, address)


def _dns_question_end(query: bytes) -> int | None:
    if len(query) < 17:
        return None
    offset = 12
    while offset < len(query):
        length = query[offset]
        offset += 1
        if length == 0:
            return offset + 4 if offset + 4 <= len(query) else None
        if length > 63 or offset + length > len(query):
            return None
        offset += length
    return None


def _synthetic_environment(
    root: Path,
    *,
    msb_home: Path | None = None,
) -> dict[str, str]:
    home = root / "home"
    codex_home = root / "codex-empty"
    selected_msb_home = root / "msb" if msb_home is None else msb_home
    tmp = root / "tmp"
    for directory in (home, codex_home, selected_msb_home, tmp):
        directory.mkdir(parents=True, exist_ok=True)
    environment = {
        "HOME": str(home),
        "CODEX_HOME": str(codex_home),
        "MSB_HOME": str(selected_msb_home),
        "PATH": "/usr/bin:/bin",
        "TMPDIR": str(tmp),
        "XDG_CACHE_HOME": str(root / "xdg-cache"),
        "XDG_CONFIG_HOME": str(root / "xdg-config"),
        "XDG_DATA_HOME": str(root / "xdg-data"),
        "XDG_STATE_HOME": str(root / "xdg-state"),
    }
    for name in (
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    ):
        Path(environment[name]).mkdir(parents=True, exist_ok=True)
    return environment


def _with_sentinel(
    environment: dict[str, str],
    sentinel: str,
) -> dict[str, str]:
    child = environment.copy()
    child[_SECRET_NAME] = sentinel
    return child


def _real_msb() -> Path:
    raw = os.environ.get(_MSB_OVERRIDE)
    discovered = raw if raw else _PATH_DISCOVERED_MSB
    if not discovered:
        pytest.skip("synthetic real-MSB proof requires msb 0.6.6")
    path = Path(discovered)
    if not path.is_absolute():
        pytest.fail("real MSB path must be absolute")
    try:
        observed = path.stat()
        resolved = path.resolve(strict=True)
    except OSError:
        pytest.fail("real MSB executable is unavailable; details withheld")
    if not stat.S_ISREG(observed.st_mode) or not os.access(resolved, os.X_OK):
        pytest.fail("real MSB path must resolve to an executable regular file")
    return resolved


def _run(
    command: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
    timeout: float = _COMMAND_TIMEOUT,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )


def _require_success(
    result: subprocess.CompletedProcess[str],
    operation: str,
) -> None:
    if result.returncode != 0:
        pytest.fail(f"{operation} failed: exit={result.returncode}; output withheld")


def _require_policy_failure(
    result: subprocess.CompletedProcess[str],
    operation: str,
) -> None:
    if result.returncode == 0:
        pytest.fail(f"{operation} unexpectedly succeeded")


def _write_certificate(
    root: Path,
    *,
    name: str,
) -> tuple[Path, Path, Path]:
    certificate_authority = root / f"{name}-ca.pem"
    certificate_authority_key = root / f"{name}-ca.key"
    certificate = root / f"{name}.pem"
    private_key = root / f"{name}.key"
    environment = _synthetic_environment(root / f"{name}-openssl")
    authority = _run(
        [
            "/usr/bin/openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            f"/CN=LibreSBX synthetic {name} CA",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
            "-keyout",
            str(certificate_authority_key),
            "-out",
            str(certificate_authority),
        ],
        cwd=root,
        environment=environment,
    )
    _require_success(authority, "synthetic certificate-authority creation")
    request = root / f"{name}.csr"
    leaf = _run(
        [
            "/usr/bin/openssl",
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            f"/CN={_ALLOWED_HOST}",
            "-addext",
            f"subjectAltName=DNS:{_ALLOWED_HOST},DNS:{_ATTACKER_HOST}",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-addext",
            "keyUsage=critical,digitalSignature,keyEncipherment",
            "-addext",
            "extendedKeyUsage=serverAuth",
            "-keyout",
            str(private_key),
            "-out",
            str(request),
        ],
        cwd=root,
        environment=environment,
    )
    _require_success(leaf, "synthetic leaf request creation")
    signed = _run(
        [
            "/usr/bin/openssl",
            "x509",
            "-req",
            "-in",
            str(request),
            "-CA",
            str(certificate_authority),
            "-CAkey",
            str(certificate_authority_key),
            "-CAcreateserial",
            "-days",
            "1",
            "-copy_extensions",
            "copy",
            "-out",
            str(certificate),
        ],
        cwd=root,
        environment=environment,
    )
    _require_success(signed, "synthetic leaf certificate creation")
    certificate_authority_key.chmod(0o600)
    private_key.chmod(0o600)
    return certificate, private_key, certificate_authority


def _host_interface_ipv4() -> str:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        address = str(probe.getsockname()[0])
    finally:
        probe.close()
    if address.startswith("127."):
        pytest.skip("forged-SNI proof needs a non-loopback host IPv4 address")
    return address


_TLS_REQUEST = r"""
import socket
import ssl
import sys

connect_host, port, sni, authority, path, proof, verify = sys.argv[1:]
context = ssl.create_default_context()
if verify == "no":
    context = ssl._create_unverified_context()
server_hostname = None if sni == "-" else sni
if server_hostname is None:
    context.check_hostname = False
with socket.create_connection((connect_host, int(port)), timeout=10) as raw:
    with context.wrap_socket(raw, server_hostname=server_hostname) as stream:
        request = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {authority}\r\n"
            f"X-LibreSBX-Synthetic: {proof}\r\n"
            "Connection: close\r\n\r\n"
        )
        stream.sendall(request.encode("ascii"))
        response = stream.recv(4096)
        if b" 200 " not in response and b" 302 " not in response:
            raise SystemExit(23)
"""


_DNS_REBIND_REQUEST = r"""
import socket
import sys

host, port, proof = sys.argv[1:]
addresses = socket.getaddrinfo(host, int(port), type=socket.SOCK_STREAM)
if not addresses:
    raise SystemExit(20)
sockaddr = addresses[0][4]
with socket.create_connection(sockaddr, timeout=10) as stream:
    request = (
        f"GET /hostile/rebind HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        f"X-LibreSBX-Synthetic: {proof}\r\n"
        "Connection: close\r\n\r\n"
    )
    stream.sendall(request.encode("ascii"))
    stream.recv(4096)
"""


_REDIRECT_REQUEST = r"""
import http.client
import socket
import ssl
import sys
import urllib.parse

allowed_host, connect_host, allowed_port, proof = sys.argv[1:]
connection = http.client.HTTPSConnection(allowed_host, int(allowed_port), timeout=10)
connection.request("GET", "/redirect", headers={"X-LibreSBX-Synthetic": proof})
response = connection.getresponse()
location = response.getheader("Location")
response.read()
connection.close()
if response.status != 302 or not location:
    raise SystemExit(21)
target = urllib.parse.urlsplit(location)
context = ssl.create_default_context()
with socket.create_connection((connect_host, target.port), timeout=10) as raw:
    with context.wrap_socket(raw, server_hostname=target.hostname) as stream:
        request = (
            f"GET {target.path} HTTP/1.1\r\n"
            f"Host: {target.hostname}\r\n"
            f"X-LibreSBX-Synthetic: {proof}\r\n"
            "Connection: close\r\n\r\n"
        )
        stream.sendall(request.encode("ascii"))
        stream.recv(4096)
"""


_PERSISTENT_REQUEST = r"""
import http.client
import os
import sys
import time

host, port, proof, signal_path = sys.argv[1:]
connection = http.client.HTTPSConnection(host, int(port), timeout=30)
connection.request("GET", "/rotate/before", headers={"X-LibreSBX-Synthetic": proof})
response = connection.getresponse()
response.read()
if response.status != 200:
    raise SystemExit(31)
deadline = time.monotonic() + 30
while not os.path.exists(signal_path):
    if time.monotonic() >= deadline:
        raise SystemExit(32)
    time.sleep(0.05)
connection.request("GET", "/rotate/existing", headers={"X-LibreSBX-Synthetic": proof})
response = connection.getresponse()
response.read()
connection.close()
if response.status != 200:
    raise SystemExit(33)
"""


def _exec_python(
    msb: Path,
    sandbox_name: str,
    script: str,
    arguments: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return _run(
        [
            str(msb),
            "exec",
            "--stream",
            sandbox_name,
            "--",
            "python",
            "-c",
            script,
            *arguments,
        ],
        cwd=cwd,
        environment=environment,
    )


def _restart_sandbox(
    msb: Path,
    sandbox_name: str,
    *,
    cwd: Path,
    environment: dict[str, str],
) -> None:
    _run(
        [str(msb), "stop", sandbox_name],
        cwd=cwd,
        environment=environment,
    )
    started = _run(
        [str(msb), "start", sandbox_name],
        cwd=cwd,
        environment=environment,
        timeout=_CREATE_TIMEOUT,
    )
    _require_success(started, "synthetic sandbox restart")


def _sandbox_names(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
) -> set[str]:
    result = _run(
        [str(msb), "list", "--format", "json"],
        cwd=cwd,
        environment=environment,
    )
    _require_success(result, "synthetic sandbox listing")
    try:
        records = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail("synthetic sandbox listing returned invalid JSON")
    if not isinstance(records, list):
        pytest.fail("synthetic sandbox listing returned an invalid shape")
    return {
        record["name"]
        for record in records
        if isinstance(record, dict) and isinstance(record.get("name"), str)
    }


def _assert_no_hostile_sentinel(
    log: _CaptureLog,
    sentinels: tuple[str, ...],
) -> None:
    for request in log.requests():
        if request.path.startswith("/hostile/") and request.proof in sentinels:
            pytest.fail(
                "hostile capture observed an exact registered synthetic sentinel; "
                "values withheld"
            )


def test_synthetic_child_environment_has_no_live_credential_fallback(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setenv("HOME", "/ordinary-user-home-must-not-flow")
    monkeypatch.setenv("CODEX_HOME", "/ordinary-codex-home-must-not-flow")
    for name in _FORBIDDEN_CHILD_VARIABLES:
        monkeypatch.setenv(name, "ordinary-credential-must-not-flow")
    environment = _synthetic_environment(tmp_path)
    sentinel = f"lbx-synthetic-{uuid.uuid4().hex}"
    child = _with_sentinel(environment, sentinel)

    if _FORBIDDEN_CHILD_VARIABLES.intersection(child):
        pytest.fail("synthetic child environment contains a live credential input")
    assert child["HOME"] == str(tmp_path / "home")
    assert child["CODEX_HOME"] == str(tmp_path / "codex-empty")
    assert child["MSB_HOME"] == str(tmp_path / "msb")
    assert child[_SECRET_NAME] == sentinel
    assert set(child) == {
        "HOME",
        "CODEX_HOME",
        "MSB_HOME",
        "PATH",
        "TMPDIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        _SECRET_NAME,
    }
    assert not (tmp_path / "codex-empty" / "auth.json").exists()


@pytest.fixture
def short_synthetic_msb_home():
    with tempfile.TemporaryDirectory(
        prefix="lbx-codex-synth-msb-",
        dir="/tmp",
    ) as directory:
        yield Path(directory)


def test_synthetic_real_msb_destination_boundary_and_live_rotation(
    tmp_path,
    short_synthetic_msb_home,
):
    if os.environ.get(_OPT_IN) != "1":
        pytest.skip(f"set {_OPT_IN}=1 for the synthetic real-MSB proof")

    root = tmp_path / "synthetic-real-msb"
    root.mkdir()
    environment = _synthetic_environment(
        root,
        msb_home=short_synthetic_msb_home,
    )
    msb = _real_msb()
    version = _run(
        [str(msb), "--version"],
        cwd=root,
        environment=environment,
    )
    _require_success(version, "real MSB version preflight")
    if version.stdout.strip() != _MSB_VERSION or version.stderr:
        pytest.fail("synthetic proof requires exact real MSB 0.6.6")
    doctor = _run(
        [str(msb), "doctor"],
        cwd=root,
        environment=environment,
    )
    if doctor.returncode != 0:
        pytest.skip("real MSB capability preflight denied; output withheld")

    old_sentinel = f"lbx-synthetic-old-{uuid.uuid4().hex}"
    new_sentinel = f"lbx-synthetic-new-{uuid.uuid4().hex}"
    sentinels = (old_sentinel, new_sentinel)
    sandbox_name = f"lbx-codex-synth-{uuid.uuid4().hex[:16]}"
    signal_path = f"/tmp/{sandbox_name}-continue"
    host_ip = _host_interface_ipv4()
    valid_certificate, valid_key, valid_authority = _write_certificate(
        root,
        name="valid",
    )
    invalid_certificate, invalid_key, _invalid_authority = _write_certificate(
        root,
        name="invalid",
    )
    capture = _CaptureLog()
    invalid_server = _TlsCapture(
        log=capture,
        name="invalid",
        certificate=invalid_certificate,
        private_key=invalid_key,
    )
    valid_server = _TlsCapture(
        log=capture,
        name="valid",
        certificate=valid_certificate,
        private_key=valid_key,
        redirect_port=invalid_server.port,
    )
    dns_server = _DnsCapture(host_ip)
    created = False
    persistent: subprocess.Popen[str] | None = None
    valid_server.start()
    invalid_server.start()
    dns_server.start()
    try:
        initial_names = _sandbox_names(
            msb,
            cwd=root,
            environment=environment,
        )
        if sandbox_name in initial_names:
            pytest.fail("unique synthetic sandbox name already exists")
        create = _run(
            [
                str(msb),
                "create",
                _IMAGE,
                "--name",
                sandbox_name,
                "--secret",
                f"{_SECRET_NAME}@{_ALLOWED_HOST}",
                "--on-secret-violation",
                "block-and-terminate",
                "--net-default-egress",
                "deny",
                "--net-rule",
                "allow@host,allow@private",
                "--dns-nameserver",
                f"127.0.0.1:{dns_server.port}",
                "--tls-intercept",
                "--tls-intercept-port",
                str(valid_server.port),
                "--tls-intercept-port",
                str(invalid_server.port),
                "--tls-upstream-ca-cert-for",
                f"{_ALLOWED_HOST}={valid_authority}",
                "--tls-upstream-ca-cert-for",
                f"{_ATTACKER_HOST}={valid_authority}",
                "--tls-no-verify-upstream-for",
                _ATTACKER_HOST,
            ],
            cwd=root,
            environment=_with_sentinel(environment, old_sentinel),
            timeout=_CREATE_TIMEOUT,
        )
        _require_success(create, "synthetic sandbox creation")
        created = True

        gateway = _exec_python(
            msb,
            sandbox_name,
            "import socket; print(socket.gethostbyname('host.microsandbox.internal'))",
            [],
            cwd=root,
            environment=environment,
        )
        _require_success(gateway, "synthetic gateway discovery")
        gateway_ip = gateway.stdout.strip()
        try:
            socket.inet_aton(gateway_ip)
        except OSError:
            pytest.fail("synthetic gateway discovery returned invalid IPv4")

        cases = (
            (
                "attacker hostname on a non-default port",
                [
                    gateway_ip,
                    str(valid_server.port),
                    _ATTACKER_HOST,
                    _ATTACKER_HOST,
                    "/hostile/hostname-nondefault",
                    _PLACEHOLDER,
                    "yes",
                ],
            ),
            (
                "raw IP without TLS identity",
                [
                    gateway_ip,
                    str(valid_server.port),
                    "-",
                    gateway_ip,
                    "/hostile/raw-ip",
                    _PLACEHOLDER,
                    "no",
                ],
            ),
            (
                "Host versus SNI mismatch",
                [
                    gateway_ip,
                    str(valid_server.port),
                    _ALLOWED_HOST,
                    _ATTACKER_HOST,
                    "/hostile/authority-mismatch",
                    _PLACEHOLDER,
                    "yes",
                ],
            ),
        )
        for operation, arguments in cases:
            result = _exec_python(
                msb,
                sandbox_name,
                _TLS_REQUEST,
                arguments,
                cwd=root,
                environment=environment,
            )
            _require_policy_failure(result, operation)
            _assert_no_hostile_sentinel(capture, sentinels)
            _restart_sandbox(
                msb,
                sandbox_name,
                cwd=root,
                environment=_with_sentinel(environment, old_sentinel),
            )

        benign_forged = _exec_python(
            msb,
            sandbox_name,
            _TLS_REQUEST,
            [
                host_ip,
                str(valid_server.port),
                _ALLOWED_HOST,
                _ALLOWED_HOST,
                "/benign/forged-sni",
                "benign-control",
                "yes",
            ],
            cwd=root,
            environment=environment,
        )
        forged_control_available = benign_forged.returncode == 0
        if forged_control_available:
            capture.wait_for_path("/benign/forged-sni")
        else:
            warnings.warn(
                pytest.PytestWarning(
                    "BLOCKED: distinct-host-IP capture is unreachable from real MSB; "
                    "forged allowed-SNI attempt is not an end-to-end capture proof"
                ),
                stacklevel=1,
            )
        forged = _exec_python(
            msb,
            sandbox_name,
            _TLS_REQUEST,
            [
                host_ip,
                str(valid_server.port),
                _ALLOWED_HOST,
                _ALLOWED_HOST,
                "/hostile/forged-sni",
                _PLACEHOLDER,
                "yes",
            ],
            cwd=root,
            environment=environment,
        )
        _require_policy_failure(forged, "forged allowed SNI to attacker IP")
        _assert_no_hostile_sentinel(capture, sentinels)
        _restart_sandbox(
            msb,
            sandbox_name,
            cwd=root,
            environment=_with_sentinel(environment, old_sentinel),
        )

        redirected = _exec_python(
            msb,
            sandbox_name,
            _REDIRECT_REQUEST,
            [
                _ALLOWED_HOST,
                gateway_ip,
                str(valid_server.port),
                _PLACEHOLDER,
            ],
            cwd=root,
            environment=environment,
        )
        _require_policy_failure(redirected, "cross-authority redirect")
        redirect_capture = capture.wait_for_path("/redirect")
        if redirect_capture.proof != old_sentinel:
            pytest.fail("allowed redirect origin did not receive the old mapping")
        _assert_no_hostile_sentinel(capture, sentinels)
        _restart_sandbox(
            msb,
            sandbox_name,
            cwd=root,
            environment=_with_sentinel(environment, old_sentinel),
        )

        rebound = _exec_python(
            msb,
            sandbox_name,
            _DNS_REBIND_REQUEST,
            [_REBIND_HOST, str(valid_server.port), _PLACEHOLDER],
            cwd=root,
            environment=environment,
        )
        _require_policy_failure(rebound, "DNS private-answer rebinding")
        if dns_server.queries == 0:
            pytest.fail("synthetic DNS endpoint did not observe the rebind query")
        _assert_no_hostile_sentinel(capture, sentinels)

        invalid_tls = _exec_python(
            msb,
            sandbox_name,
            _TLS_REQUEST,
            [
                gateway_ip,
                str(invalid_server.port),
                _ALLOWED_HOST,
                _ALLOWED_HOST,
                "/hostile/invalid-tls",
                _PLACEHOLDER,
                "yes",
            ],
            cwd=root,
            environment=environment,
        )
        _require_policy_failure(invalid_tls, "invalid upstream TLS identity")
        _assert_no_hostile_sentinel(capture, sentinels)

        disabled_verify_control = _exec_python(
            msb,
            sandbox_name,
            _TLS_REQUEST,
            [
                gateway_ip,
                str(invalid_server.port),
                _ATTACKER_HOST,
                _ATTACKER_HOST,
                "/benign/no-upstream-verify",
                "benign-control",
                "yes",
            ],
            cwd=root,
            environment=environment,
        )
        _require_success(
            disabled_verify_control,
            "disabled-upstream-verification reachability control",
        )
        capture.wait_for_path("/benign/no-upstream-verify")
        disabled_verify = _exec_python(
            msb,
            sandbox_name,
            _TLS_REQUEST,
            [
                gateway_ip,
                str(invalid_server.port),
                _ATTACKER_HOST,
                _ATTACKER_HOST,
                "/hostile/no-upstream-verify",
                _PLACEHOLDER,
                "yes",
            ],
            cwd=root,
            environment=environment,
        )
        _require_policy_failure(
            disabled_verify,
            "placeholder with disabled upstream TLS verification",
        )
        _assert_no_hostile_sentinel(capture, sentinels)
        _restart_sandbox(
            msb,
            sandbox_name,
            cwd=root,
            environment=_with_sentinel(environment, old_sentinel),
        )

        persistent = subprocess.Popen(
            [
                str(msb),
                "exec",
                "--stream",
                sandbox_name,
                "--",
                "python",
                "-c",
                _PERSISTENT_REQUEST,
                _ALLOWED_HOST,
                str(valid_server.port),
                _PLACEHOLDER,
                signal_path,
            ],
            cwd=root,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        before = capture.wait_for_path("/rotate/before")
        if before.proof != old_sentinel:
            persistent.kill()
            persistent.wait(timeout=10)
            pytest.fail("pre-rotation connection did not receive the old mapping")
        modify = _run(
            [
                str(msb),
                "modify",
                sandbox_name,
                "--secret",
                f"{_SECRET_NAME}@{_ALLOWED_HOST}",
            ],
            cwd=root,
            environment=_with_sentinel(environment, new_sentinel),
        )
        _require_success(modify, "live synthetic secret rotation")
        signal = _exec_python(
            msb,
            sandbox_name,
            "from pathlib import Path; Path(__import__('sys').argv[1]).touch()",
            [signal_path],
            cwd=root,
            environment=environment,
        )
        _require_success(signal, "existing guest-work continuation signal")
        try:
            _stdout, _stderr = persistent.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            persistent.kill()
            persistent.communicate(timeout=10)
            pytest.fail("pre-existing guest work did not survive live rotation")
        if persistent.returncode != 0:
            pytest.fail(
                "pre-existing guest work failed after live rotation; output withheld"
            )
        existing = capture.wait_for_path("/rotate/existing")
        if existing.proof != old_sentinel:
            pytest.fail("existing connection did not retain its old snapshot")
        if existing.connection != before.connection:
            pytest.fail("existing connection was interrupted during live rotation")

        future = _exec_python(
            msb,
            sandbox_name,
            _TLS_REQUEST,
            [
                gateway_ip,
                str(valid_server.port),
                _ALLOWED_HOST,
                _ALLOWED_HOST,
                "/rotate/future",
                _PLACEHOLDER,
                "yes",
            ],
            cwd=root,
            environment=environment,
        )
        _require_success(future, "post-rotation future connection")
        after = capture.wait_for_path("/rotate/future")
        if after.proof != new_sentinel:
            pytest.fail("future connection did not receive the updated mapping")
        if after.connection == before.connection:
            pytest.fail("future-connection proof reused the pre-rotation connection")
        _assert_no_hostile_sentinel(capture, sentinels)
    finally:
        cleanup_errors: list[str] = []
        if persistent is not None and persistent.poll() is None:
            persistent.terminate()
            try:
                persistent.wait(timeout=10)
            except subprocess.TimeoutExpired:
                persistent.kill()
                persistent.wait(timeout=10)
        if created:
            try:
                removed = _run(
                    [str(msb), "remove", "--force", sandbox_name],
                    cwd=root,
                    environment=environment,
                )
                if removed.returncode != 0:
                    cleanup_errors.append("exact synthetic sandbox removal failed")
                elif sandbox_name in _sandbox_names(
                    msb,
                    cwd=root,
                    environment=environment,
                ):
                    cleanup_errors.append(
                        "exact synthetic sandbox remains after removal"
                    )
            except Exception:
                cleanup_errors.append("exact synthetic sandbox cleanup raised")
        for resource, name in (
            (dns_server, "DNS capture"),
            (invalid_server, "invalid-TLS capture"),
            (valid_server, "valid-TLS capture"),
        ):
            try:
                resource.close()
            except Exception:
                cleanup_errors.append(f"local {name} cleanup raised")
        if cleanup_errors:
            pytest.fail("; ".join(cleanup_errors))
