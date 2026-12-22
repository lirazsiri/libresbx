"""Compact synthetic-only smoke test for the real Microsandbox boundary.

The baseline upstream source is superradcompany/microsandbox v0.6.6 commit
2367d506103f87fe733d7252c3202b278eadef88. Its tests own the protocol details:

* ``crates/network/lib/secrets/handler.rs``:
  ``exact_host_requires_dns_pin_for_tls_intercepted_secret``,
  ``tls_intercepted_http_host_must_match_sni``, and
  ``tls_intercepted_http2_authority_must_match_sni``;
* ``crates/network/lib/policy/types.rs``:
  ``hostname_source_sni_denies_spoofed_claim_on_unrelated_ip``;
* ``sdk/rust/tests/tls.rs``:
  ``tls_scoped_no_verify_accepts_live_self_signed_upstream``; and
* ``crates/network/lib/secrets/handle.rs``:
  ``rotate_swaps_value_for_future_loads``.

This file intentionally tests only LibreSBX's CLI integration seam.
"""

from __future__ import annotations

import http.client
import http.server
import json
import os
import pwd
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from libresbx.microsandbox_backend import (
    MicrosandboxPlan,
    _require_supported_microsandbox,
)


_OPT_IN = "LIBRESBX_REAL_MSB_CODEX_SYNTHETIC"
_MSB_OVERRIDE = "LIBRESBX_TEST_MSB"
_DISCOVERED_MSB = shutil.which("msb")
_SECRET_NAME = "LIBRESBX_SYNTHETIC_SECRET"
_PLACEHOLDER = f"$MSB_{_SECRET_NAME}"
_ALLOWED_HOST = "host.microsandbox.internal"
_DISALLOWED_HOST = "disallowed.synthetic.invalid"
_IMAGE = "python:3.12-alpine"
_COMMAND_TIMEOUT = 120.0
_CREATE_TIMEOUT = 10 * 60.0
_LIBKRUNFW_FILENAMES = ("libkrunfw.so", "libkrunfw.so.5")
_BASE_CHILD_KEYS = frozenset(
    {
        "MSB_HOME",
        "PATH",
        "TMPDIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    }
)


@dataclass(frozen=True)
class _Request:
    connection: int
    path: str
    authorizations: tuple[str, ...]
    proofs: tuple[str, ...]


class _Capture:
    def __init__(self, certificate: Path, private_key: Path) -> None:
        capture = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                capture.record(
                    self.connection,
                    self.path,
                    tuple(self.headers.get_all("Authorization", ())),
                    tuple(self.headers.get_all("X-LibreSBX-Synthetic", ())),
                )
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, _format: str, *_arguments: object) -> None:
                return

        self._condition = threading.Condition()
        self._connection_ids: dict[int, int] = {}
        self._requests: list[_Request] = []
        self._server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self._server.daemon_threads = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate, private_key)
        self._server.socket = context.wrap_socket(
            self._server.socket,
            server_side=True,
        )
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="libresbx-synthetic-tls-capture",
            daemon=True,
        )
        self._thread.start()

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def record(
        self,
        connection: socket.socket,
        path: str,
        authorizations: tuple[str, ...],
        proofs: tuple[str, ...],
    ) -> None:
        identity = id(connection)
        with self._condition:
            connection_id = self._connection_ids.setdefault(
                identity,
                len(self._connection_ids) + 1,
            )
            self._requests.append(
                _Request(connection_id, path, authorizations, proofs)
            )
            self._condition.notify_all()

    def wait(self, path: str, timeout: float = 30.0) -> _Request:
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for request in self._requests:
                    if request.path == path:
                        return request
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    pytest.fail(f"TLS capture did not observe {path!r}")
                self._condition.wait(remaining)

    def disallowed_saw(self, sentinels: tuple[str, ...]) -> bool:
        with self._condition:
            return any(
                request.path.startswith("/disallowed/")
                and any(
                    sentinel in value
                    for value in (*request.authorizations, *request.proofs)
                    for sentinel in sentinels
                )
                for request in self._requests
            )

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)
        if self._thread.is_alive():
            pytest.fail("synthetic TLS capture did not stop")


def _synthetic_environment(
    root: Path,
    *,
    msb_home: Path | None = None,
) -> dict[str, str]:
    paths = {
        "MSB_HOME": root / "msb" if msb_home is None else msb_home,
        "TMPDIR": root / "tmp",
        "XDG_CACHE_HOME": root / "cache",
        "XDG_CONFIG_HOME": root / "config",
        "XDG_DATA_HOME": root / "data",
        "XDG_STATE_HOME": root / "state",
    }
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    return {
        **{name: str(path) for name, path in paths.items()},
        "PATH": "/usr/bin:/bin",
    }


def _with_sentinel(
    environment: dict[str, str],
    sentinel: str,
) -> dict[str, str]:
    child = environment.copy()
    child[_SECRET_NAME] = sentinel
    return child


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
        pytest.fail(f"{operation} failed; exit={result.returncode}; output withheld")


def _real_msb() -> Path:
    candidate = os.environ.get(_MSB_OVERRIDE) or _DISCOVERED_MSB
    if not candidate:
        pytest.fail("opted-in synthetic smoke requires an installed msb")
    path = Path(candidate)
    if not path.is_absolute():
        pytest.fail("real MSB path must be absolute")
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        pytest.fail("real MSB executable is unavailable; details withheld")
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        pytest.fail("real MSB path must resolve to an executable regular file")
    return resolved


def _with_installed_runtime(
    environment: dict[str, str],
    msb: Path,
) -> dict[str, str]:
    configured = os.environ.get("MSB_LIBKRUNFW_PATH")
    installed_lib = msb.parent.parent / "lib"
    user_lib = (
        Path(pwd.getpwuid(os.getuid()).pw_dir) / ".microsandbox" / "lib"
    )
    candidates = (
        *((Path(configured),) if configured else ()),
        *(installed_lib / name for name in _LIBKRUNFW_FILENAMES),
        *(user_lib / name for name in _LIBKRUNFW_FILENAMES),
    )
    for candidate in candidates:
        if candidate.is_file():
            child = environment.copy()
            child["MSB_LIBKRUNFW_PATH"] = str(candidate.resolve())
            return child
    pytest.fail("opted-in synthetic smoke requires the installed libkrunfw")


def _sandbox_names(
    msb: Path,
    *,
    cwd: Path,
    environment: dict[str, str],
) -> set[str]:
    command = [str(msb), "list", "--format", "json"]
    result = _run(command, cwd=cwd, environment=environment)
    _require_success(result, "exact sandbox listing")
    try:
        records = json.loads(result.stdout)
    except json.JSONDecodeError:
        pytest.fail("exact sandbox listing returned invalid JSON")
    if not isinstance(records, list):
        pytest.fail("exact sandbox listing returned an invalid shape")
    return {
        record["name"]
        for record in records
        if isinstance(record, dict) and isinstance(record.get("name"), str)
    }


def _write_certificate(
    root: Path,
    environment: dict[str, str],
) -> tuple[Path, Path]:
    openssl = Path("/usr/bin/openssl")
    if not openssl.is_file():
        pytest.fail("opted-in synthetic smoke requires host openssl")
    certificate = root / "capture.pem"
    private_key = root / "capture.key"
    result = _run(
        [
            str(openssl),
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            f"/CN={_ALLOWED_HOST}",
            "-addext",
            f"subjectAltName=DNS:{_ALLOWED_HOST},DNS:{_DISALLOWED_HOST}",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-keyout",
            str(private_key),
            "-out",
            str(certificate),
        ],
        cwd=root,
        environment=environment,
    )
    _require_success(result, "synthetic certificate creation")
    private_key.chmod(0o600)
    return certificate, private_key


_ONE_REQUEST = r"""
import json
import socket
import ssl
import sys

connect_host, port, sni, authority, path, encoded_headers = sys.argv[1:]
headers = json.loads(encoded_headers)
with socket.create_connection((connect_host, int(port)), timeout=15) as raw:
    context = ssl.create_default_context()
    with context.wrap_socket(raw, server_hostname=sni) as stream:
        request = f"GET {path} HTTP/1.1\r\nHost: {authority}\r\n"
        for name, value in headers:
            request += f"{name}: {value}\r\n"
        request += "Connection: close\r\n\r\n"
        stream.sendall(request.encode("ascii"))
        if b" 200 " not in stream.recv(4096):
            raise SystemExit(23)
"""


_PERSISTENT_REQUEST = r"""
import http.client
import ssl
import sys

host, port, placeholder = sys.argv[1:]
connection = http.client.HTTPSConnection(
    host,
    int(port),
    context=ssl.create_default_context(),
    timeout=30,
)
for path in ("/rotation/before", "/rotation/existing"):
    connection.request(
        "GET",
        path,
        headers={"Authorization": f"Bearer {placeholder}"},
    )
    response = connection.getresponse()
    response.read()
    if response.status != 200:
        raise SystemExit(31)
    if path.endswith("before") and not sys.stdin.readline():
        raise SystemExit(32)
connection.close()
"""


def _request_headers(
    msb: Path,
    sandbox_name: str,
    *,
    connect_host: str,
    port: int,
    sni: str,
    authority: str,
    path: str,
    headers: tuple[tuple[str, str], ...],
    cwd: Path,
    environment: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return _exec_python(
        msb,
        sandbox_name,
        _ONE_REQUEST,
        [
            connect_host,
            str(port),
            sni,
            authority,
            path,
            json.dumps(headers, separators=(",", ":")),
        ],
        cwd=cwd,
        environment=environment,
    )


def _assert_exact_header_matrix(
    capture: _Capture,
    msb: Path,
    sandbox_name: str,
    *,
    phase: str,
    expected_sentinel: str,
    forbidden_sentinels: tuple[str, ...],
    port: int,
    cwd: Path,
    environment: dict[str, str],
) -> None:
    cases = (
        (
            "positive",
            (("Authorization", f"Bearer {_PLACEHOLDER}"),),
            (f"Bearer {expected_sentinel}",),
            (),
        ),
        (
            "other-header",
            (("X-LibreSBX-Synthetic", _PLACEHOLDER),),
            (),
            (_PLACEHOLDER,),
        ),
        (
            "no-scheme",
            (("Authorization", _PLACEHOLDER),),
            (_PLACEHOLDER,),
            (),
        ),
        (
            "wrong-scheme",
            (("Authorization", f"Token {_PLACEHOLDER}"),),
            (f"Token {_PLACEHOLDER}",),
            (),
        ),
        (
            "combined",
            (("Authorization", f"Bearer {_PLACEHOLDER} suffix"),),
            (f"Bearer {_PLACEHOLDER} suffix",),
            (),
        ),
        (
            "duplicate",
            (
                ("Authorization", f"Bearer {_PLACEHOLDER}"),
                ("Authorization", f"Token {_PLACEHOLDER}"),
            ),
            (
                f"Bearer {_PLACEHOLDER}",
                f"Token {_PLACEHOLDER}",
            ),
            (),
        ),
    )
    for name, headers, expected_authorizations, expected_proofs in cases:
        path = f"/exact/{phase}/{name}"
        result = _request_headers(
            msb,
            sandbox_name,
            connect_host=_ALLOWED_HOST,
            port=port,
            sni=_ALLOWED_HOST,
            authority=_ALLOWED_HOST,
            path=path,
            headers=headers,
            cwd=cwd,
            environment=environment,
        )
        _require_success(result, f"{phase} exact-header {name} request")
        request = capture.wait(path)
        if request.authorizations != expected_authorizations:
            pytest.fail(
                f"{phase} exact-header {name} Authorization values were not exact"
            )
        if request.proofs != expected_proofs:
            pytest.fail(f"{phase} exact-header {name} proof values were not exact")
        if name != "positive" and any(
            sentinel in value
            for value in (*request.authorizations, *request.proofs)
            for sentinel in forbidden_sentinels
        ):
            pytest.fail(
                f"{phase} exact-header negative request received a sentinel"
            )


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


def test_synthetic_child_environment_has_no_live_credential_fallback(
    tmp_path,
    monkeypatch,
):
    forbidden = {"HOME", "CODEX_HOME", "OPENAI_API_KEY"}
    for name in forbidden:
        monkeypatch.setenv(name, "ordinary-host-state-must-not-flow")
    environment = _synthetic_environment(tmp_path)
    child = _with_sentinel(environment, f"lbx-synthetic-{uuid.uuid4().hex}")

    if forbidden.intersection(child):
        pytest.fail("synthetic child environment contains forbidden host state")
    if set(environment) != _BASE_CHILD_KEYS:
        pytest.fail("synthetic base child environment is not exactly allowlisted")
    if set(child) != _BASE_CHILD_KEYS | {_SECRET_NAME}:
        pytest.fail("synthetic secret child environment is not exactly allowlisted")


@pytest.fixture
def short_synthetic_msb_home():
    with tempfile.TemporaryDirectory(prefix="lbx-msb-", dir="/tmp") as directory:
        yield Path(directory)


def test_synthetic_real_msb_destination_boundary_and_live_rotation(
    tmp_path,
    short_synthetic_msb_home,
):
    if os.environ.get(_OPT_IN) != "1":
        pytest.skip(f"set {_OPT_IN}=1 for the synthetic real-MSB smoke")

    root = tmp_path / "synthetic-real-msb"
    root.mkdir()
    environment = _synthetic_environment(root, msb_home=short_synthetic_msb_home)
    msb = _real_msb()
    environment = _with_installed_runtime(environment, msb)
    _require_supported_microsandbox(
        str(msb),
        environment=environment,
        dependencies=None,
        minimum_version=(0, 6, 6),
    )
    doctor = _run([str(msb), "doctor"], cwd=root, environment=environment)
    _require_success(doctor, "real MSB capability preflight")

    old_sentinel = f"lbx-synthetic-old-{uuid.uuid4().hex}"
    new_sentinel = f"lbx-synthetic-new-{uuid.uuid4().hex}"
    sandbox_name = f"lbx-codex-synth-{uuid.uuid4().hex[:16]}"
    production_plan = MicrosandboxPlan.build(
        cwd=str(root),
        image=_IMAGE,
        agent="codex",
        cpus="1",
        memory="1G",
        host_environment={"OPENAI_API_KEY": old_sentinel},
    )
    plan = replace(
        production_plan,
        sandbox_name=sandbox_name,
        secrets=((_SECRET_NAME, _ALLOWED_HOST),),
        secret_environment=((_SECRET_NAME, old_sentinel),),
    )
    certificate, private_key = _write_certificate(root, environment)
    capture = _Capture(certificate, private_key)
    persistent: subprocess.Popen[str] | None = None
    cleanup_armed = False
    cleanup_errors: list[str] = []
    try:
        if sandbox_name in _sandbox_names(
            msb,
            cwd=root,
            environment=environment,
        ):
            pytest.fail("unique exact synthetic sandbox name already exists")
        cleanup_armed = True
        production_create = list(plan.create_argv(str(msb)))
        generic_secret = f"{_SECRET_NAME}@{_ALLOWED_HOST}"
        secret_index = production_create.index("--secret")
        if production_create[secret_index + 1] != generic_secret:
            pytest.fail("synthetic create argv has an unexpected secret binding")
        production_create[secret_index : secret_index + 2] = [
            "--secret-exact-header",
            f"{generic_secret};header=Authorization;scheme=Bearer",
        ]
        violation_index = production_create.index("--on-secret-violation")
        if production_create[violation_index + 1] != "block-and-terminate":
            pytest.fail("synthetic create argv has an unexpected violation action")
        production_create[violation_index + 1] = "passthrough"
        create = _run(
            [
                *production_create[:-1],
                "--net-default-egress",
                "deny",
                "--net-rule",
                "allow@host,allow@private",
                "--tls-intercept",
                "--tls-intercept-port",
                str(capture.port),
                "--tls-upstream-ca-cert",
                str(certificate),
                production_create[-1],
            ],
            cwd=root,
            environment=plan.secret_child_environment(environment),
            timeout=_CREATE_TIMEOUT,
        )
        _require_success(create, "synthetic sandbox creation")

        gateway = _exec_python(
            msb,
            sandbox_name,
            (
                "import socket; "
                f"print(socket.gethostbyname({_ALLOWED_HOST!r}))"
            ),
            [],
            cwd=root,
            environment=environment,
        )
        _require_success(gateway, "controlled host-route discovery")
        gateway_ip = gateway.stdout.strip()
        try:
            socket.inet_aton(gateway_ip)
        except OSError:
            pytest.fail("controlled host-route discovery returned invalid IPv4")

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
                str(capture.port),
                _PLACEHOLDER,
            ],
            cwd=root,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        before = capture.wait("/rotation/before")
        if before.authorizations != (f"Bearer {old_sentinel}",):
            pytest.fail("intended authority did not receive the initial mapping")

        _assert_exact_header_matrix(
            capture,
            msb,
            sandbox_name,
            phase="before",
            expected_sentinel=old_sentinel,
            forbidden_sentinels=(old_sentinel, new_sentinel),
            port=capture.port,
            cwd=root,
            environment=environment,
        )

        rotated_plan = replace(
            plan,
            secret_environment=((_SECRET_NAME, new_sentinel),),
        )
        modify = _run(
            list(rotated_plan.modify_secret_argv(str(msb), _SECRET_NAME)),
            cwd=root,
            environment=rotated_plan.secret_child_environment(environment),
        )
        _require_success(modify, "live synthetic secret rotation")
        if persistent.poll() is not None:
            pytest.fail("pre-existing guest process was interrupted by rotation")

        _assert_exact_header_matrix(
            capture,
            msb,
            sandbox_name,
            phase="after",
            expected_sentinel=new_sentinel,
            forbidden_sentinels=(old_sentinel, new_sentinel),
            port=capture.port,
            cwd=root,
            environment=environment,
        )
        after = capture.wait("/exact/after/positive")
        if after.connection == before.connection:
            pytest.fail("future connection reused the pre-rotation connection")

        try:
            persistent.communicate(input="\n", timeout=45)
        except subprocess.TimeoutExpired:
            persistent.kill()
            persistent.communicate(timeout=10)
            pytest.fail("pre-existing guest process did not survive rotation")
        if persistent.returncode != 0:
            pytest.fail("pre-existing guest process failed; output withheld")
        existing = capture.wait("/rotation/existing")
        if existing.authorizations != (f"Bearer {old_sentinel}",):
            pytest.fail("pre-existing connection did not retain its snapshot")
        if existing.connection != before.connection:
            pytest.fail("pre-existing connection was interrupted by rotation")

        reachable = _request_headers(
            msb,
            sandbox_name,
            connect_host=gateway_ip,
            port=capture.port,
            sni=_DISALLOWED_HOST,
            authority=_DISALLOWED_HOST,
            path="/disallowed/reachable-control",
            headers=(("Authorization", "Bearer benign-route-control"),),
            cwd=root,
            environment=environment,
        )
        _require_success(reachable, "reachable disallowed-authority control")
        capture.wait("/disallowed/reachable-control")
        passthrough = _request_headers(
            msb,
            sandbox_name,
            connect_host=gateway_ip,
            port=capture.port,
            sni=_DISALLOWED_HOST,
            authority=_DISALLOWED_HOST,
            path="/disallowed/sentinel",
            headers=(("Authorization", f"Bearer {_PLACEHOLDER}"),),
            cwd=root,
            environment=environment,
        )
        _require_success(passthrough, "disallowed-authority passthrough")
        disallowed = capture.wait("/disallowed/sentinel")
        if disallowed.authorizations != (f"Bearer {_PLACEHOLDER}",):
            pytest.fail("disallowed authority did not receive the literal placeholder")
        if capture.disallowed_saw((old_sentinel, new_sentinel)):
            pytest.fail("disallowed authority observed an exact sentinel; value withheld")
    finally:
        if persistent is not None and persistent.poll() is None:
            persistent.terminate()
            try:
                persistent.wait(timeout=10)
            except subprocess.TimeoutExpired:
                persistent.kill()
                persistent.wait(timeout=10)
        if cleanup_armed:
            try:
                removed = _run(
                    [str(msb), "remove", "--force", sandbox_name],
                    cwd=root,
                    environment=environment,
                )
                remaining = _sandbox_names(
                    msb,
                    cwd=root,
                    environment=environment,
                )
                if removed.returncode != 0 and sandbox_name in remaining:
                    cleanup_errors.append("exact synthetic sandbox removal failed")
                if sandbox_name in remaining:
                    cleanup_errors.append("exact synthetic sandbox remains after cleanup")
            except Exception:
                cleanup_errors.append("exact synthetic sandbox cleanup raised")
        try:
            capture.close()
        except Exception:
            cleanup_errors.append("synthetic TLS capture cleanup raised")
        if cleanup_errors:
            pytest.fail("; ".join(cleanup_errors))
