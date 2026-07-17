"""Infrastructure failures shared by the sandbox capabilities."""

from __future__ import annotations

from enum import Enum


class OutputStream(Enum):
    """The user-visible stream on which a failure is reported."""

    STDOUT = "stdout"
    STDERR = "stderr"


class InfrastructureFailure(Exception):
    """A handled failure to prepare or start the sandbox.

    Workload exit statuses are represented by ``CommandOutcome`` instead.  This
    exception contains only the information the CLI needs to preserve the
    existing message, stream, and exit-code behavior.
    """

    def __init__(
        self,
        message: str,
        *,
        stream: OutputStream = OutputStream.STDOUT,
        exit_code: int = 1,
    ) -> None:
        super().__init__(message)
        self._message = message
        self._stream = stream
        self._exit_code = exit_code

    @property
    def message(self) -> str:
        return self._message

    @property
    def stream(self) -> OutputStream:
        return self._stream

    @property
    def exit_code(self) -> int:
        return self._exit_code
