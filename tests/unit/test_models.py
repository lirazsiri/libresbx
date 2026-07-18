"""Unit contracts for values shared across sandbox capabilities."""

import pytest

from libresbx.models import CommandOutcome


@pytest.mark.parametrize(
    ("returncode", "exit_code", "signal"),
    [(0, 0, None), (17, 17, None), (-9, None, 9)],
)
def test_command_outcome_round_trips_process_returncodes(
    returncode, exit_code, signal
):
    outcome = CommandOutcome.from_returncode(returncode)

    assert outcome.exit_code == exit_code
    assert outcome.signal == signal
    assert outcome.returncode == returncode


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"exit_code": 0, "signal": 9},
        {"exit_code": -1},
        {"signal": 0},
        {"signal": -1},
    ],
)
def test_command_outcome_rejects_ambiguous_or_invalid_status(arguments):
    with pytest.raises(ValueError):
        CommandOutcome(**arguments)
