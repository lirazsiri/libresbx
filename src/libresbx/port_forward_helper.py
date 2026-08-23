"""Installed entry point for one sandbox's retained SSH forwarding process."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .port_forwards import (
    DesiredState,
    ForwardingKey,
    ForwardState,
    HelperStatus,
    OwnerPaths,
    PortForwardError,
    ProcessLease,
    acquire_helper_lock,
    atomic_write_json,
    current_process_lease,
    helper_argument_parser,
    listeners_are_available,
    read_desired,
    ssh_forward_argv,
    write_lease,
    write_status,
)


STOPPED_POLL_SECONDS = 2.0
RECONNECT_MIN_SECONDS = 0.25
RECONNECT_MAX_SECONDS = 2.0
PROVIDER_TIMEOUT_SECONDS = 5.0
SSH_READY_SECONDS = 0.25


@dataclass(frozen=True)
class ProviderObservation:
    state: str
    diagnostic: str = ""


class ForwardingHelper:
    def __init__(
        self,
        *,
        paths: OwnerPaths,
        msb: str,
        ssh: str,
        key: ForwardingKey,
        environment: Mapping[str, str],
    ) -> None:
        if not all(os.path.isabs(value) for value in (msb, ssh, str(key.private))):
            raise PortForwardError("helper executables and key must use absolute paths")
        self.paths = paths
        self.msb = msb
        self.ssh = ssh
        self.key = key
        self.environment = dict(environment)
        self.lease = current_process_lease()
        self._stop = False
        self._reload = True
        self._ssh_child: subprocess.Popen[bytes] | None = None

    def request_stop(self, _number: int, _frame: object) -> None:
        self._stop = True

    def request_reload(self, _number: int, _frame: object) -> None:
        self._reload = True

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGHUP, self.request_reload)

    def run(self) -> int:
        self.install_signal_handlers()
        write_lease(self.paths, self.lease)
        desired: DesiredState | None = None
        backoff = RECONNECT_MIN_SECONDS
        next_inspection = 0.0
        try:
            while not self._stop:
                loaded = read_desired(self.paths)
                if loaded is None or not loaded.mappings:
                    return 0
                changed = desired is None or loaded.revision != desired.revision
                if changed:
                    self._terminate_ssh()
                    desired = loaded
                    self._reload = False
                    backoff = RECONNECT_MIN_SECONDS
                assert desired is not None
                now = time.monotonic()
                if self._ssh_child is not None:
                    if self._ssh_child.poll() is None:
                        self._write_status(desired, ForwardState.ACTIVE)
                        self._wait_for_change(RECONNECT_MIN_SECONDS)
                        continue
                    self._ssh_child = None
                    self._write_status(
                        desired,
                        ForwardState.RECONNECTING,
                        "SSH forwarding transport exited; reconnecting",
                    )
                    self._wait_for_change(backoff)
                    backoff = min(RECONNECT_MAX_SECONDS, backoff * 2)
                    continue
                if now < next_inspection:
                    self._wait_for_change(min(RECONNECT_MIN_SECONDS, next_inspection - now))
                    continue
                observed = self._inspect_owner(desired)
                if observed.state == "retired":
                    self._retire_state()
                    return 0
                if observed.state == "waiting":
                    self._write_status(desired, ForwardState.WAITING, observed.diagnostic)
                    next_inspection = time.monotonic() + STOPPED_POLL_SECONDS
                    self._wait_for_change(STOPPED_POLL_SECONDS)
                    continue
                if observed.state == "transient":
                    self._write_status(
                        desired, ForwardState.RECONNECTING, observed.diagnostic
                    )
                    self._wait_for_change(backoff)
                    backoff = min(RECONNECT_MAX_SECONDS, backoff * 2)
                    continue
                all_listeners = tuple(
                    listener
                    for mapping in desired.mappings
                    for listener in mapping.listeners
                )
                if not listeners_are_available(all_listeners):
                    self._write_status(
                        desired,
                        ForwardState.CONFLICT,
                        "one or more exact host listeners are already in use",
                    )
                    self._wait_for_change(RECONNECT_MAX_SECONDS)
                    continue
                self._start_ssh(desired)
                time.sleep(SSH_READY_SECONDS)
                if self._ssh_child.poll() is None:
                    self._write_status(desired, ForwardState.ACTIVE)
                    backoff = RECONNECT_MIN_SECONDS
                else:
                    self._ssh_child = None
                    self._write_status(
                        desired,
                        ForwardState.RECONNECTING,
                        "OpenSSH forwarding transport could not start",
                    )
                    self._wait_for_change(backoff)
                    backoff = min(RECONNECT_MAX_SECONDS, backoff * 2)
        finally:
            self._terminate_ssh()
            try:
                self.paths.lease.unlink()
            except FileNotFoundError:
                pass
            loaded = read_desired(self.paths)
            if loaded is None or not loaded.mappings:
                for path in (self.paths.desired, self.paths.status):
                    try:
                        path.unlink()
                    except FileNotFoundError:
                        pass
        return 0

    def _wait_for_change(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while not self._stop and time.monotonic() < deadline:
            if self._reload:
                self._reload = False
                return
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))

    def _write_status(
        self,
        desired: DesiredState,
        state: ForwardState,
        diagnostic: str = "",
    ) -> None:
        write_status(
            self.paths,
            HelperStatus(
                desired.owner,
                desired.revision,
                state,
                diagnostic,
                self.lease.pid,
                self.lease.start_time,
                self._ssh_child.pid if self._ssh_child is not None else None,
            ),
        )

    def _inspect_owner(self, desired: DesiredState) -> ProviderObservation:
        try:
            completed = subprocess.run(
                (
                    self.msb,
                    "inspect",
                    "--format",
                    "json",
                    desired.owner.sandbox,
                ),
                env=self.environment,
                check=False,
                capture_output=True,
                text=True,
                timeout=PROVIDER_TIMEOUT_SECONDS,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return ProviderObservation("transient", f"provider inspection failed: {error}")
        if completed.returncode != 0:
            return self._confirm_absence(desired, completed.stderr or completed.stdout)
        try:
            document = json.loads(completed.stdout)
        except (TypeError, json.JSONDecodeError):
            return ProviderObservation("transient", "provider inspection returned invalid JSON")
        if not isinstance(document, dict):
            return ProviderObservation("transient", "provider inspection returned invalid state")
        labels = _inspection_labels(document)
        if (
            labels.get("sbx.managed") != "true"
            or labels.get("sbx.identity") != desired.owner.identity
            or labels.get("sbx.creation") != desired.owner.creation
        ):
            return ProviderObservation("retired", "sandbox incarnation was replaced")
        if document.get("status") == "Running":
            return ProviderObservation("running")
        if document.get("status") in {"Stopped", "Crashed"}:
            return ProviderObservation("waiting", "sandbox is stopped")
        return ProviderObservation(
            "transient", f"sandbox state is {document.get('status')!r}"
        )

    def _confirm_absence(
        self, desired: DesiredState, inspect_diagnostic: str
    ) -> ProviderObservation:
        try:
            completed = subprocess.run(
                (self.msb, "list", "--format", "json"),
                env=self.environment,
                check=False,
                capture_output=True,
                text=True,
                timeout=PROVIDER_TIMEOUT_SECONDS,
            )
            listed = json.loads(completed.stdout) if completed.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError):
            listed = None
        if isinstance(listed, list) and all(
            not isinstance(item, dict) or item.get("name") != desired.owner.sandbox
            for item in listed
        ):
            return ProviderObservation("retired", "sandbox no longer exists")
        detail = inspect_diagnostic.strip() or "provider inspection failed"
        return ProviderObservation("transient", detail)

    def _start_ssh(self, desired: DesiredState) -> None:
        argv = ssh_forward_argv(
            desired,
            executable=self.msb,
            ssh_executable=self.ssh,
            key=self.key,
        )
        self._ssh_child = subprocess.Popen(
            argv,
            env=self.environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )

    def _terminate_ssh(self) -> None:
        child = self._ssh_child
        self._ssh_child = None
        if child is None or child.poll() is not None:
            return
        child.terminate()
        try:
            child.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2.0)

    def _retire_state(self) -> None:
        self._terminate_ssh()
        for path in (self.paths.desired, self.paths.status, self.paths.lease):
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def _inspection_labels(document: Mapping[str, object]) -> Mapping[str, object]:
    active = document.get("active_config")
    if isinstance(active, dict):
        labels = active.get("labels")
        return labels if isinstance(labels, dict) else {}
    configured = document.get("config")
    if isinstance(configured, dict):
        labels = configured.get("labels")
        return labels if isinstance(labels, dict) else {}
    return {}


def _notify(fd: int | None, message: str) -> None:
    if fd is None:
        return
    try:
        os.write(fd, (message + "\n").encode())
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def main(argv: Sequence[str] | None = None) -> int:
    arguments = helper_argument_parser().parse_args(argv)
    paths = OwnerPaths(Path(arguments.state_dir))
    ready_fd = arguments.ready_fd
    lock = acquire_helper_lock(paths)
    if lock is None:
        _notify(ready_fd, "already-running")
        return 0
    try:
        desired = read_desired(paths)
        if desired is None or not desired.mappings:
            _notify(ready_fd, "empty")
            return 0
        helper = ForwardingHelper(
            paths=paths,
            msb=arguments.msb,
            ssh=arguments.ssh,
            key=ForwardingKey(Path(arguments.key), Path(str(arguments.key) + ".pub")),
            environment=os.environ,
        )
        helper.install_signal_handlers()
        write_lease(paths, helper.lease)
        _notify(ready_fd, "ready")
        return helper.run()
    except (OSError, PortForwardError, subprocess.SubprocessError) as error:
        _notify(ready_fd, f"error: {error}")
        print(f"libresbx port helper: {error}", file=sys.stderr)
        return 1
    finally:
        os.close(lock)


if __name__ == "__main__":
    raise SystemExit(main())
