"""OpenCode provider selection and the raw-key boundary."""

import json
import io
import subprocess
from types import SimpleNamespace
from pathlib import Path

import pytest

from libresbx.environment_templates import builtin_template
from libresbx import microsandbox_backend as backend
from libresbx.errors import InfrastructureFailure
from libresbx.microsandbox_backend import MicrosandboxPlan, format_dry_run
from libresbx.opencode_credentials import (
    OPENROUTER_PLACEHOLDER,
    OpenCodeDependencies,
    resolve_opencode_settings,
)


def config(tmp_path, source):
    home = tmp_path / "home"
    directory = home / ".config" / "opencode"
    directory.mkdir(parents=True)
    (directory / "opencode.jsonc").write_text(source)
    return {"HOME": str(home), "PATH": "/fixture/bin"}


def test_local_jsonc_copies_only_model_names_and_endpoint_without_host_secrets(tmp_path):
    environment = config(tmp_path, '''{
      // host config may contain credentials and executable integrations
      "model": "ollama/qwen3.5:9b",
      "plugins": ["private-plugin"],
      "mcp": {"secret": "host-mcp-token"},
      "providers": {"ollama": {
        "settings": {"baseURL": "http://127.0.0.1:11434/v1", "apiKey": "host-local-key"},
        "headers": {"X-Secret": "header-key"},
        "models": {"qwen3.5:9b": {"settings": {"apiKey": "model-key"}}}
      }},
    }''')
    def unexpected(*_args, **_kwargs):
        pytest.fail("local model must not export OpenRouter credentials")
    result = resolve_opencode_settings(("opencode",), environment, dependencies=OpenCodeDependencies(which=unexpected))
    assert result.host_tcp_ports == (11434,)
    assert result.openrouter_key is None
    document = json.loads(result.config_json)
    assert document["providers"]["ollama"]["settings"] == {"baseURL": "http://host.microsandbox.internal:11434/v1"}
    assert document["providers"]["ollama"]["models"] == {"qwen3.5:9b": {}}
    for secret in ("host-mcp-token", "host-local-key", "header-key", "model-key", "private-plugin"):
        assert secret not in result.config_json


@pytest.mark.parametrize("arguments, expected", [
    (("opencode",), "ollama/qwen3.5:9b"),
    (("opencode", "-m", "ollama/other:8b"), "ollama/other:8b"),
])
def test_host_ollama_models_work_without_opencode_configuration(tmp_path, arguments, expected):
    calls = []
    def urlopen(url, **kwargs):
        calls.append((url, kwargs))
        return io.BytesIO(b'{"models":[{"name":"qwen3.5:9b"},{"name":"other:8b"}]}')
    deps = OpenCodeDependencies(
        which=lambda name, **kw: "/bin/ollama" if name == "ollama" else None,
        urlopen=urlopen,
    )
    result = resolve_opencode_settings(arguments, {"HOME": str(tmp_path)}, dependencies=deps)
    document = json.loads(result.config_json)
    assert document["model"] == expected
    assert document["providers"]["ollama"]["settings"] == {
        "baseURL": "http://host.microsandbox.internal:11434/v1",
    }
    assert set(document["providers"]["ollama"]["models"]) == {"qwen3.5:9b", "other:8b"}
    assert result.host_tcp_ports == (11434,)
    assert result.openrouter_key is None
    assert calls == [("http://127.0.0.1:11434/api/tags", {"timeout": 2})]


@pytest.mark.parametrize("ollama_installed", (False, True))
def test_no_configured_or_discovered_model_uses_opencode_default(tmp_path, ollama_installed):
    def which(name, **kwargs):
        assert name == "ollama"
        return "/bin/ollama" if ollama_installed else None

    deps = OpenCodeDependencies(
        which=which,
        urlopen=lambda *a, **k: io.BytesIO(b'{"models":[]}'),
    )
    result = resolve_opencode_settings(("opencode",), {"HOME": str(tmp_path)}, dependencies=deps)
    document = json.loads(result.config_json)
    assert "model" not in document
    assert document["providers"] == {}
    assert document["update"] == "disable"
    assert result.model is None
    assert result.openrouter_key is None
    assert result.host_tcp_ports == ()


@pytest.mark.parametrize("model", ("opencode/example-free", "opencode-go/example-free"))
def test_explicit_native_model_uses_builtin_provider(tmp_path, model):
    environment = config(tmp_path, json.dumps({
        "model": model,
        "providers": {model.split("/")[0]: {"settings": {"apiKey": "host-key"}}},
    }))
    result = resolve_opencode_settings(("opencode",), environment)
    document = json.loads(result.config_json)
    assert document["model"] == model
    assert document["providers"] == {}
    assert result.openrouter_key is None
    assert result.host_tcp_ports == ()


def test_explicit_openrouter_model_uses_fixed_authority_and_never_configured_proxy(tmp_path):
    environment = config(tmp_path, '{"model":"ollama/local","providers":{"openrouter":{"settings":{"baseURL":"https://attacker.invalid","apiKey":"inline-secret"}}}}')
    environment["OPENROUTER_API_KEY"] = "synthetic-openrouter-key"
    result = resolve_opencode_settings(("opencode", "run", "-m", "openrouter/openrouter/auto"), environment)
    assert result.openrouter_key == "synthetic-openrouter-key"
    assert result.host_tcp_ports == ()
    assert "https://openrouter.ai/api/v1" in result.config_json
    assert "attacker.invalid" not in result.config_json
    assert "synthetic-openrouter-key" not in repr(result)
    assert "synthetic-openrouter-key" not in result.config_json


def test_export_selects_only_active_openrouter_key(tmp_path):
    environment = config(tmp_path, '{"model":"openrouter/openrouter/auto"}')
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, json.dumps([
            {"active": False, "integrationID": "openrouter", "value": {"type": "key", "key": "old-key"}},
            {"active": True, "integrationID": "openrouter", "value": {"type": "key", "key": "active-key"}},
        ]).encode(), b"")
    result = resolve_opencode_settings(("opencode",), environment, dependencies=OpenCodeDependencies(which=lambda *a, **k: "/bin/opencode", bounded_run=run))
    assert result.openrouter_key == "active-key"
    assert calls[0][0] == ("/bin/opencode", "auth", "export", "openrouter")
    assert calls[0][1]["output_limit"] == 65536


@pytest.mark.parametrize("output", (b"not json secret-value", b"{}", b"[]", b'[{"active":true,"integrationID":"other","value":{"type":"key","key":"secret-value"}}]'))
def test_export_errors_never_include_host_output(tmp_path, output):
    environment = config(tmp_path, '{"model":"openrouter/openrouter/auto"}')
    deps = OpenCodeDependencies(which=lambda *a, **k: "/bin/opencode", bounded_run=lambda argv, **kw: subprocess.CompletedProcess(argv, 0, output, b"secret-stderr"))
    with pytest.raises(ValueError, match="OpenRouter requires") as error:
        resolve_opencode_settings(("opencode",), environment, dependencies=deps)
    assert "secret-value" not in str(error.value)
    assert "secret-stderr" not in str(error.value)


@pytest.mark.parametrize("url", ("https://evil.invalid/v1", "http://key@localhost:11434/v1", "http://localhost:11434/v1?key=secret", "file:///host/key"))
def test_local_endpoints_do_not_copy_url_credentials_or_expose_other_hosts(tmp_path, url):
    environment = config(tmp_path, json.dumps({"model": "local/model", "providers": {"local": {"settings": {"baseURL": url}}}}))
    with pytest.raises(ValueError, match="loopback") as error:
        resolve_opencode_settings(("opencode",), environment)
    assert "key=secret" not in str(error.value)


def test_openrouter_plan_uses_placeholder_and_keeps_reuse_header_restrictions(tmp_path):
    environment = config(tmp_path, '{"model":"openrouter/openrouter/auto"}')
    environment["OPENROUTER_API_KEY"] = "synthetic-raw-openrouter-key"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("opencode", home=environment["HOME"], docker=False)
    plan = MicrosandboxPlan.build(str(workspace), ("opencode",), template=template, agent="opencode", host_environment=environment, cpus="1", memory="1G")
    assert dict(plan.environment)["OPENROUTER_API_KEY"] == OPENROUTER_PLACEHOLDER
    assert plan.secrets == (("OPENROUTER_API_KEY", "openrouter.ai"),)
    assert dict(plan.secret_environment)["OPENROUTER_API_KEY"] == "synthetic-raw-openrouter-key"
    argv = plan.create_argv("/usr/bin/msb")
    assert "OPENROUTER_API_KEY:headers=[Authorization]@openrouter.ai" in argv
    assert "--secret-violation-action" in argv
    assert "headers=[Authorization]" in " ".join(plan.modify_secret_argv("/usr/bin/msb", "OPENROUTER_API_KEY"))
    assert "synthetic-raw-openrouter-key" not in format_dry_run(plan, "/usr/bin/msb")
    assert "synthetic-raw-openrouter-key" not in repr(plan)
    assert not any("opencode.db" in p.source or "auth.json" in p.source for p in plan.projections)


def test_cli_preferences_use_private_post_create_copy(tmp_path):
    environment = config(tmp_path, '{"model":"openrouter/openrouter/auto"}')
    environment["OPENROUTER_API_KEY"] = "fixture-key"
    cli = Path(environment["HOME"]) / ".config" / "opencode" / "cli.json"
    cli.write_text('{"session":{"thinking":"show"}}')
    template = builtin_template("opencode", home=environment["HOME"], docker=False)
    plan = MicrosandboxPlan.build(
        str(tmp_path), ("opencode",), template=template, agent="opencode",
        host_environment=environment,
    )
    creation = plan.create_argv("/bin/msb")
    destination = "/home/agent/.config/opencode/cli.json"
    assert not any(destination in argument for argument in creation)
    copies = plan.builtin_agent_state_copy_argv("/bin/msb")
    assert len(copies) == 1
    mkdir, copy, ownership = copies[0]
    assert mkdir[-1] == "mkdir -p /home/agent/.config/opencode"
    assert copy == ("/bin/msb", "copy", "--quiet", str(cli), f"{plan.sandbox_name}:{destination}")
    assert ownership[ownership.index("--user") + 1] == "root"
    assert ownership[-1] == (
        "chown -h --reference=/home/agent/.config/opencode -- " + destination
        + " && chmod u+rw -- " + destination
    )


def test_provider_and_model_changes_select_new_settings_but_key_rotation_reuses(tmp_path):
    environment = config(tmp_path, '{"model":"openrouter/openrouter/free"}')
    environment["OPENROUTER_API_KEY"] = "initial-key"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    template = builtin_template("opencode", home=environment["HOME"], docker=False)
    def plan(model, key):
        return MicrosandboxPlan.build(
            str(workspace), ("opencode", "run", "-m", model),
            template=template, agent="opencode",
            host_environment={**environment, "OPENROUTER_API_KEY": key},
            cpus="1", memory="1G",
        )
    first = plan("openrouter/openrouter/free", "initial-key")
    rotated = plan("openrouter/openrouter/free", "rotated-key")
    changed = plan("openrouter/openrouter/auto", "initial-key")
    assert first.identity == rotated.identity
    assert first.reuse_identity == rotated.reuse_identity
    assert first.reuse_identity != changed.reuse_identity
    assert dict(rotated.secret_environment)["OPENROUTER_API_KEY"] == "rotated-key"


def test_lifecycle_reload_from_host_login_preserves_header_restriction(monkeypatch):
    monkeypatch.setattr(backend, "load_openrouter_key", lambda env: "rotated-host-key")
    inspected = SimpleNamespace(
        labels={backend._AGENT_KIND_LABEL: "opencode"},
        declared_secrets=(("OPENROUTER_API_KEY", "openrouter.ai"),),
    )
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")
    environment = backend._lifecycle_reconcile_secrets(
        run, "/bin/msb", "disposable", {"HOME": "/fixture"}, inspected,
    )
    assert environment["OPENROUTER_API_KEY"] == "rotated-host-key"
    assert calls[0][0] == (
        "/bin/msb", "modify", "--secret",
        "OPENROUTER_API_KEY:headers=[Authorization]@openrouter.ai", "disposable",
    )
    assert calls[0][1]["env"]["OPENROUTER_API_KEY"] == "rotated-host-key"


def test_openrouter_requires_header_restriction_support_before_runtime_mutation(tmp_path):
    environment = config(tmp_path, '{"model":"openrouter/openrouter/auto"}')
    environment["OPENROUTER_API_KEY"] = "fixture-key"
    template = builtin_template("opencode", home=environment["HOME"], docker=False)
    plan = MicrosandboxPlan.build(
        str(tmp_path), ("opencode",), template=template, agent="opencode",
        host_environment=environment, cpus="1", memory="1G",
    )
    calls = []
    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "msb 0.6.8\n", "")
    session = backend.MicrosandboxSession(
        plan, executable="/bin/msb", host_environment=environment,
        dependencies=backend.MicrosandboxDependencies(run=run),
    )
    with pytest.raises(InfrastructureFailure, match="OpenCode credential isolation requires"):
        session.prepare()
    assert calls == [("/bin/msb", "--version")]
    settings = resolve_opencode_settings(("opencode",), environment)
    document = json.loads(settings.config_json)
    assert document["model"] == "openrouter/openrouter/auto"
    assert document["providers"]["openrouter"]["models"] == {"openrouter/auto": {}}
