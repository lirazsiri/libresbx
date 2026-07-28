"""Opt-in real proof that host Claude's own CLI performs the OAuth refresh.

This never reads, mutates, or reuses the actual `~/.claude` state: it copies
the real credentials document into a scratch `HOME`, corrupts only the copy's
access token, and proves `_refresh_with_claude_cli` (invoked through
`ClaudeOAuthPreflight.reconcile`) causes the real, installed `claude` CLI to
rotate it via the stored refresh token -- exactly the mechanism this session's
manual research confirmed -- with no observable side effects outside that one
scratch credentials file (no project hooks, no CLAUDE.md, no MCP servers).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from libresbx.claude_credentials import (
    ClaudeCredentialDependencies,
    ClaudeCredentialFailure,
    ClaudeOAuthPreflight,
    load_claude_oauth_credentials,
)


@pytest.fixture(scope="module")
def real_login_home():
    """Capture the real HOME/PATH before the per-test isolation fixture hides them.

    `tests/conftest.py`'s autouse `isolated_user_environment` fixture redirects
    HOME/PATH for every test to keep ordinary tests off the developer's real
    state. Because this fixture is module-scoped, pytest instantiates it
    before that function-scoped autouse fixture applies, so it observes the
    real environment.
    """

    if os.environ.get("LIBRESBX_REAL_HOST_AGENTS") != "1":
        pytest.skip(
            "set LIBRESBX_REAL_HOST_AGENTS=1 for the real Claude refresh proof"
        )
    claude_value = shutil.which("claude")
    if claude_value is None:
        pytest.skip("real Claude refresh proof prerequisite unavailable: no claude")
    real_home = os.environ.get("HOME")
    if not real_home:
        pytest.skip("real Claude refresh proof prerequisite unavailable: no HOME")
    real_credentials = Path(real_home) / ".claude" / ".credentials.json"
    real_profile = Path(real_home) / ".claude.json"
    if not real_credentials.is_file() or not real_profile.is_file():
        pytest.skip(
            "real Claude refresh proof prerequisite unavailable: not logged in"
        )
    return {"home": Path(real_home), "path": os.environ.get("PATH", "")}


def test_real_claude_cli_repairs_a_corrupted_access_token(
    tmp_path, real_login_home
):
    """The full round-trip this session's manual scratch-HOME research used."""

    real_home = real_login_home["home"]
    scratch_home = tmp_path / "real-refresh-scratch-home"
    scratch_home.mkdir(mode=0o700)
    credentials_path = scratch_home / ".claude" / ".credentials.json"
    profile_path = scratch_home / ".claude.json"
    credentials_path.parent.mkdir(mode=0o700)
    shutil.copy2(real_home / ".claude" / ".credentials.json", credentials_path)
    shutil.copy2(real_home / ".claude.json", profile_path)

    document = json.loads(credentials_path.read_text())
    original_access_token = document["claudeAiOauth"]["accessToken"]
    real_expires_at_ms = document["claudeAiOauth"]["expiresAt"]
    document["claudeAiOauth"]["accessToken"] = (
        "sk-ant-oat01-libresbx-real-refresh-proof-corrupted-token"
    )
    credentials_path.write_text(json.dumps(document))
    credentials_path.chmod(0o600)

    selected = load_claude_oauth_credentials(str(credentials_path), str(profile_path))

    # A canary hook that would prove --safe-mode failed to suppress it.
    hook_marker = tmp_path / "hook-fired.marker"
    project_settings = scratch_home / ".claude" / "settings.json"
    project_settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": (
                                        f"touch {hook_marker}"
                                    ),
                                }
                            ]
                        }
                    ]
                }
            }
        )
    )

    environment = {
        "HOME": str(scratch_home),
        "PATH": real_login_home["path"],
    }
    preflight = ClaudeOAuthPreflight(
        str(credentials_path),
        str(profile_path),
        selected_account_identity=selected.account_identity,
        environment=environment,
        dependencies=ClaudeCredentialDependencies(
            # Force the "needs refresh" branch regardless of the real
            # expiresAt value by making the trusted clock appear to be
            # exactly at that expiry.
            wall_clock=lambda: real_expires_at_ms / 1000.0,
        ),
    )

    try:
        result = preflight.reconcile()
    except ClaudeCredentialFailure as error:
        pytest.fail(f"real Claude refresh proof failed: {error}")

    assert result.access_token != "sk-ant-oat01-libresbx-real-refresh-proof-corrupted-token"
    assert result.access_token != original_access_token
    refreshed = json.loads(credentials_path.read_text())
    assert refreshed["claudeAiOauth"]["accessToken"] == result.access_token
    assert not hook_marker.exists()

    real_credentials_after = json.loads(
        (real_home / ".claude" / ".credentials.json").read_text()
    )
    assert real_credentials_after["claudeAiOauth"]["accessToken"] == (
        original_access_token
    )
