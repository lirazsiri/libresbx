"""Release selection, prompt cadence, and updater command behavior."""

import io
import json
import os
from types import SimpleNamespace
import sys
from urllib.error import HTTPError, URLError

import pytest
from packaging.version import Version

from libresbx import cli, updates
from libresbx.updates import fcntl
from libresbx.sbx_compat import classify, CompatibilityError, HelpRequest, UpdateRequest


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def updater(tmp_path, monkeypatch):
    environment = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    clock = [1_000_000.0]
    installed = []
    checked = []
    release = updates.Release("v0.13.0", Version("0.13.0"))
    monkeypatch.setattr(updates.time, "time", lambda: clock[0])
    monkeypatch.setattr(updates, "_managed_install", lambda env: tmp_path / ".local/bin/sbx")
    monkeypatch.setattr(updates.metadata, "version", lambda name: "0.12.0")
    monkeypatch.setattr(updates, "latest_release", lambda: checked.append(True) or release)
    monkeypatch.setattr(updates, "install_release", lambda value, env: installed.append(value))
    monkeypatch.setattr(updates, "sys", SimpleNamespace(
        stdin=Terminal("no\n"), stdout=Terminal(), stderr=Terminal(), prefix=sys.prefix,
    ))
    return environment, clock, checked, installed


def test_decline_suppresses_checks_and_prompts_for_full_24_hours(updater):
    env, clock, checked, installed = updater
    assert updates.check_for_update(env) is None
    assert "Install now?" in updates.sys.stderr.getvalue()
    clock[0] += updates.DAY - 1
    assert updates.check_for_update(env) is None
    assert len(checked) == 1
    assert updates.sys.stderr.getvalue().count("Install now?") == 1
    clock[0] += 1
    assert updates.check_for_update(env) is None
    assert len(checked) == 2
    assert updates.sys.stderr.getvalue().count("Install now?") == 2
    assert installed == []


def test_decline_deadline_starts_when_user_answers(updater, monkeypatch):
    env, clock, *_ = updater
    class SlowAnswer(Terminal):
        def readline(self):
            clock[0] += 100
            return "no\n"
    monkeypatch.setattr(updates.sys, "stdin", SlowAnswer())
    updates.check_for_update(env)
    state = json.loads(updates._state_path(env).read_text())
    assert state["next_check"] == clock[0] + updates.DAY


@pytest.mark.parametrize("answer", ["", "\n", "n\n", "something else\n"])
def test_only_explicit_yes_installs(updater, monkeypatch, answer):
    env, _, _, installed = updater
    monkeypatch.setattr(updates.sys, "stdin", Terminal(answer))
    updates.check_for_update(env)
    assert not installed


@pytest.mark.parametrize("disabled", ["stdin", "stdout", "stderr", "CI", "LIBRESBX_NO_UPDATE_CHECK"])
def test_noninteractive_and_disabled_commands_do_not_check(updater, monkeypatch, disabled):
    env, _, checked, _ = updater
    if disabled in {"stdin", "stdout", "stderr"}:
        monkeypatch.setattr(updates.sys, disabled, io.StringIO())
    else:
        env[disabled] = "1"
    assert updates.check_for_update(env) is None
    assert not checked
    assert not updates._state_path(env).exists()


def test_explicit_update_bypasses_decline_and_noninteractive_suppression(updater, monkeypatch):
    env, _, checked, installed = updater
    updates.check_for_update(env)
    monkeypatch.setattr(updates.sys, "stdin", io.StringIO())
    env["LIBRESBX_NO_UPDATE_CHECK"] = "1"
    assert updates.check_for_update(env, explicit=True) == 0
    assert len(checked) == 2
    assert len(installed) == 1


@pytest.mark.parametrize("current", ["0.13.0", "0.14.0"])
def test_current_or_newer_install_never_downgrades(updater, monkeypatch, capsys, current):
    env, _, _, installed = updater
    monkeypatch.setattr(updates.metadata, "version", lambda name: current)
    assert updates.check_for_update(env, explicit=True) == 0
    assert "up to date" in capsys.readouterr().out
    assert not installed


def test_check_failure_is_quiet_and_throttled_but_explicit_update_reports_it(updater, monkeypatch):
    env, *_ = updater
    def fail():
        raise updates.UpdateError("network unavailable")
    monkeypatch.setattr(updates, "latest_release", fail)
    assert updates.check_for_update(env) is None
    assert not updates.sys.stderr.getvalue()
    assert updates._state_path(env).is_file()
    assert updates.check_for_update(env, explicit=True) == 1
    assert "network unavailable" in updates.sys.stderr.getvalue()


def test_accepted_update_restarts_original_command_with_same_environment(updater, monkeypatch):
    env, _, _, installed = updater
    monkeypatch.setattr(updates.sys, "stdin", Terminal("yes\n"))
    class Restarted(BaseException):
        pass
    def restart(path, args, environment):
        assert path.replace("\\", "/").endswith("/.local/bin/sbx")
        assert args == [path, "--memory", "2G", "codex"]
        assert environment == env
        raise Restarted
    if os.name == "nt":
        monkeypatch.setattr(updates.subprocess, "call", lambda args, env: restart(args[0], args, env))
    else:
        monkeypatch.setattr(os, "execve", restart)
    with pytest.raises(Restarted):
        updates.check_for_update(env, ["--memory", "2G", "codex"])
    assert len(installed) == 1


def test_failed_accepted_update_stops_instead_of_running_old_modules(updater, monkeypatch):
    env, *_ = updater
    monkeypatch.setattr(updates.sys, "stdin", Terminal("y\n"))
    def fail(*args):
        raise updates.UpdateError("install failed")
    monkeypatch.setattr(updates, "install_release", fail)
    assert updates.check_for_update(env, ["codex"]) == 1
    assert "install failed" in updates.sys.stderr.getvalue()


def test_concurrent_invocation_does_not_prompt_twice(updater):
    env, _, checked, _ = updater
    path = updates._state_path(env)
    path.parent.mkdir(parents=True)
    with path.open("a+") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert updates.check_for_update(env) is None
        assert not checked
        assert updates.check_for_update(env, explicit=True) == 1


@pytest.mark.parametrize("content", ["broken", "[]", '{"next_check": null}'])
def test_invalid_local_state_is_replaced(updater, content):
    env, _, checked, _ = updater
    path = updates._state_path(env)
    path.parent.mkdir(parents=True)
    path.write_text(content)
    assert updates.check_for_update(env) is None
    assert checked
    assert json.loads(path.read_text())["next_check"] > 0


def test_release_selection_uses_latest_release_endpoint(monkeypatch):
    def get(request, timeout):
        assert request.full_url.endswith("/releases/latest")
        assert timeout == 3
        return io.BytesIO(b'{"tag_name":"v0.13.0","draft":false,"prerelease":false}')
    monkeypatch.setattr(updates, "urlopen", get)
    assert updates.latest_release() == updates.Release("v0.13.0", Version("0.13.0"))


@pytest.mark.parametrize("field", ["draft", "prerelease"])
def test_unpublished_or_prerelease_is_never_selected(monkeypatch, field):
    data = {"tag_name": "v0.13.0", field: True}
    monkeypatch.setattr(updates, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(data).encode()))
    assert updates.latest_release() is None


@pytest.mark.parametrize("tag", ["main", "v0.13.0rc1", "v0.13.0-beta.1", "../main", 3])
def test_only_stable_version_tags_are_installable(monkeypatch, tag):
    data = {"tag_name": tag, "draft": False, "prerelease": False}
    monkeypatch.setattr(updates, "urlopen", lambda *a, **kw: io.BytesIO(json.dumps(data).encode()))
    with pytest.raises(updates.UpdateError):
        updates.latest_release()


@pytest.mark.parametrize("error,expected", [
    (HTTPError("url", 404, "Not Found", {}, None), None),
    (HTTPError("url", 403, "Rate limited", {}, None), "HTTP 403"),
    (URLError("offline"), "Could not check"),
])
def test_release_http_errors_are_understandable(monkeypatch, error, expected):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(updates, "urlopen", fail)
    if expected is None:
        assert updates.latest_release() is None
    else:
        with pytest.raises(updates.UpdateError, match=expected):
            updates.latest_release()


def test_update_is_local_command_with_local_help(monkeypatch):
    assert isinstance(classify(["update"]), UpdateRequest)
    assert classify(["update", "--help"]) == HelpRequest("update")
    assert classify(["help", "update"]) == HelpRequest("update")
    for args in (["update", "main"], ["update", "--force"], ["--debug", "update"]):
        with pytest.raises(CompatibilityError):
            classify(args)
    called = []
    monkeypatch.setattr(cli, "check_for_update", lambda env, **kw: called.append(kw) or 7)
    assert cli.main(["update"], environment={"HOME": "/fixture"}) == 7
    assert called == [{"explicit": True}]


@pytest.mark.parametrize("arguments", [["--help"], ["help", "update"], ["update", "--help"]])
def test_help_does_not_check_updates(monkeypatch, arguments):
    def unexpected(*args, **kwargs):
        pytest.fail("Help must not check the network")
    monkeypatch.setattr(cli, "check_for_update", unexpected)
    assert cli.main(arguments) == 0


def test_package_managers_own_upgrades_even_when_uv_is_present(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setattr(updates.shutil, "which", lambda *a, **kw: pytest.fail("probed uv"))
    with pytest.raises(updates.UpdateError, match="package manager"):
        updates._managed_install({"HOME": str(tmp_path)})


def test_standalone_update_checks_command_ownership(tmp_path, monkeypatch):
    root = tmp_path / "tools"
    prefix = root / "libresbx"
    prefix.mkdir(parents=True)
    (prefix / ".libresbx-standalone").touch()
    launcher = prefix / "Scripts/sbx.exe" if os.name == "nt" else tmp_path / ".local/bin/sbx"
    launcher.parent.mkdir(parents=True)
    if os.name == "nt":
        launcher.touch()
    else:
        (prefix / "bin").mkdir()
        (prefix / "bin/sbx").touch()
        launcher.symlink_to(prefix / "bin/sbx")
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(updates, "__file__", str(prefix / "updates.py"))
    monkeypatch.setattr(updates, "_uv", lambda env: "uv")
    monkeypatch.setattr(updates.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=str(root)))
    assert updates._managed_install({"HOME": str(tmp_path)}) == launcher
    launcher.unlink()
    if os.name != "nt":
        launcher.touch()
    with pytest.raises(updates.UpdateError, match="launcher"):
        updates._managed_install({"HOME": str(tmp_path)})
