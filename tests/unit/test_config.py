from pathlib import Path

import pytest

from libresbx.config import (
    ConfigAmendment,
    ConfigDocument,
    ConfigStore,
    encode_project_path,
)
from libresbx.errors import InfrastructureFailure, OutputStream
from libresbx.models import SyncHook, SyncHookSource


def store_for(project: Path, tmp_path: Path) -> ConfigStore:
    return ConfigStore(
        str(project),
        home=str(tmp_path / "home"),
        xdg_config_home=str(tmp_path / "xdg"),
    )


def test_paths_live_under_flat_host_config_store(tmp_path):
    project = tmp_path / "workspace" / "repo"
    project.mkdir(parents=True)
    store = store_for(project, tmp_path)
    encoded = encode_project_path(str(project.resolve()))

    assert "/" not in encoded
    assert "%" not in encoded
    assert encoded.endswith("-workspace-repo")
    assert store.root == str(tmp_path / "xdg" / "libresbx")
    assert store.global_path == str(tmp_path / "xdg" / "libresbx" / "config")
    assert store.project_dir == str(
        tmp_path / "xdg" / "libresbx" / "projects" / encoded
    )
    assert store.path == str(Path(store.project_dir) / "config")
    assert store.global_template_path == str(tmp_path / "xdg" / "libresbx" / "template")
    assert store.project_template_path == str(Path(store.project_dir) / "template")


def test_absent_document_loads_empty(tmp_path):
    assert store_for(tmp_path, tmp_path).load() == ConfigDocument()


def test_absolute_xdg_config_home_supports_load_and_save_without_home(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    store = ConfigStore(
        str(project), home=None, xdg_config_home=str(tmp_path / "xdg")
    )
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text("no-net\n")

    assert store.load().net is False

    saved = store.amend(ConfigAmendment(cpus="2"))

    assert saved == store.path
    assert Path(saved).read_text() == "cpus 2\n"


def test_load_preserves_order_duplicates_and_document_relative_identity(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    relative = project / "relative"
    relative.mkdir()
    store = ConfigStore(
        str(project), home=str(home), xdg_config_home=str(tmp_path / "xdg")
    )
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "# retained comment\n\nno-net\n"
        "bind relative\nbind ./relative\nro-bind ~/shared\n"
    )

    document = store.load()

    assert document == ConfigDocument(
        net=False,
        binds=(str(relative), str(relative)),
        ro_binds=(str(home / "shared"),),
    )


def test_load_merges_global_and_project_config(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    store = store_for(project, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text(
        "no-net\ncpus 2\nenv GLOBAL=yes\ntemplate global\n"
    )
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "memory 8G\nenv PROJECT=yes\ntemplate project\nbind data\n"
    )

    document = store.load()

    assert document.net is False
    assert document.cpus == "2"
    assert document.memory == "8G"
    assert document.environment == (("GLOBAL", "yes"), ("PROJECT", "yes"))
    assert document.template == "project"
    assert document.binds == (str(project / "data"),)


def test_sync_hooks_preserve_global_slots_and_project_replace_append_order(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    store = store_for(project, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text(
        "sync-hook alpha /global/alpha\n"
        "sync-hook beta /global/beta\n"
        "sync-hook gamma /global/gamma\n"
    )
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "sync-hook beta /project/beta\n"
        "no-sync-hook gamma\n"
        "sync-hook delta /project/delta\n"
    )

    document = store.load()

    assert document.sync_hooks == (
        SyncHook("alpha", "/global/alpha", store.global_path, 1),
        SyncHook("beta", "/project/beta", store.path, 1),
        SyncHook("delta", "/project/delta", store.path, 3),
    )
    assert document.sync_hook_sources == (
        SyncHookSource(store.global_path, 1),
        SyncHookSource(store.global_path, 2),
        SyncHookSource(store.global_path, 3),
        SyncHookSource(store.path, 1),
        SyncHookSource(store.path, 2),
        SyncHookSource(store.path, 3),
    )


def test_sync_hook_load_is_fresh_for_target_root(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    first_store = store_for(first, tmp_path)
    second_store = store_for(second, tmp_path)
    Path(first_store.path).parent.mkdir(parents=True)
    Path(first_store.path).write_text("sync-hook target /hooks/first\n")
    Path(second_store.path).parent.mkdir(parents=True)
    Path(second_store.path).write_text("sync-hook target /hooks/second\n")

    assert first_store.load().sync_hooks[0].executable == "/hooks/first"
    assert second_store.load().sync_hooks[0].executable == "/hooks/second"
    Path(first_store.path).write_text("sync-hook target /hooks/fresh\n")
    assert first_store.load().sync_hooks[0].executable == "/hooks/fresh"


@pytest.mark.parametrize(
    ("global_text", "project_text", "fragment", "line"),
    (
        ("no-sync-hook alpha\n", "", "allowed only in project", 1),
        (
            "sync-hook alpha /hooks/a\nsync-hook alpha /hooks/b\n",
            "",
            "appears more than once",
            2,
        ),
        (
            "sync-hook alpha /hooks/a\n",
            "no-sync-hook alpha\nsync-hook alpha /hooks/b\n",
            "appears more than once",
            2,
        ),
        ("", "no-sync-hook missing\n", "undefined global hook", 1),
        ("sync-hook bad/name /hooks/a\n", "", "invalid sync hook name", 1),
        ("sync-hook alpha relative\n", "", "must be an absolute path", 1),
        ("sync-hook alpha\n", "", "requires exactly", 1),
        ("sync-hook alpha /hooks/a extra\n", "", "requires exactly", 1),
        ("sync-hook alpha /hooks/a\n", "no-sync-hook\n", "requires exactly", 1),
    ),
)
def test_sync_hook_configuration_errors_include_path_and_line(
    tmp_path, global_text, project_text, fragment, line
):
    project = tmp_path / "project"
    project.mkdir()
    store = store_for(project, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text(global_text)
    if project_text:
        Path(store.path).parent.mkdir(parents=True)
        Path(store.path).write_text(project_text)

    with pytest.raises(InfrastructureFailure) as caught:
        store.load()

    expected_path = store.path if project_text else store.global_path
    assert caught.value.message.startswith(f"{expected_path}:{line}:")
    assert fragment in caught.value.message


def test_project_keepalive_overrides_global_autostop(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    store = store_for(project, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text("autostop\n")
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("keepalive\ncpus 2\n")

    assert store.load().autostop is False

    Path(store.global_path).write_text("")
    Path(store.path).write_text("autostop\nautostop\n")
    assert store.load().autostop is True


def test_loads_resources_and_environment(tmp_path):
    store = store_for(tmp_path, tmp_path)
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "cpus 4\nmemory 8G\nenv MODE=development\nenv EMPTY=\n"
    )

    document = store.load()

    assert document.cpus == "4"
    assert document.memory == "8G"
    assert document.environment == (("MODE", "development"), ("EMPTY", ""))


def test_git_seed_mode_loads_overrides_and_saves(tmp_path):
    store = store_for(tmp_path, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text("git-seed-mode hardened\n")
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("git-seed-mode fast\n")

    assert store.load().git_seed_mode == "fast"

    store.amend(ConfigAmendment(git_seed_mode="hardened"))
    assert Path(store.path).read_text() == "git-seed-mode hardened\n"


@pytest.mark.parametrize("value", ["quick", "HARDENED"])
def test_git_seed_mode_rejects_unknown_values(tmp_path, value):
    store = store_for(tmp_path, tmp_path)
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(f"git-seed-mode {value}\n")

    with pytest.raises(InfrastructureFailure, match="'fast' or 'hardened'"):
        store.load()


def test_loads_one_opaque_template_selector(tmp_path):
    store = store_for(tmp_path, tmp_path)
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text("template ./templates/dev environment\n")

    document = store.load()

    assert document.template == "./templates/dev environment"


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("bogus /tmp\n", "unknown directive 'bogus'"),
        ("bind\n", "'bind' requires a PATH argument"),
        ("kvm\n", "unknown directive 'kvm'"),
        ("bwrap\n", "unknown directive 'bwrap'"),
        ("env TOKEN\n", "'env' requires a NAME=VALUE argument"),
        ("template\n", "'template' requires a SELECTOR argument"),
        ("template first\ntemplate second\n", "'template' may appear only once"),
    ],
)
def test_load_raises_one_structured_failure_for_invalid_documents(
    tmp_path, text, fragment
):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text(text)

    with pytest.raises(InfrastructureFailure) as caught:
        store.load()

    assert fragment in caught.value.message
    assert caught.value.stream is OutputStream.STDERR
    assert caught.value.exit_code == 1
    assert str(path) in caught.value.message


def test_project_local_dot_libresbx_is_ignored(tmp_path):
    (tmp_path / ".libresbx").write_text("no-net\nbwrap\ntemplate malicious\n")

    assert store_for(tmp_path, tmp_path).load() == ConfigDocument()


def test_amend_adds_no_net_and_deduplicates_by_identity(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    store = store_for(tmp_path, tmp_path)
    config = Path(store.path)
    config.parent.mkdir(parents=True)
    config.write_text("# keep\nkvm\nbind first\n")

    result = store.amend(
        ConfigAmendment(
            net=False,
            binds=(str(first), "./first"),
            ro_binds=(str(second),),
        )
    )

    assert result == str(config)
    assert config.read_text() == (
        "# keep\nkvm\nbind first\nno-net\n" f"ro-bind {second}\n"
    )


def test_amend_empty_creates_an_empty_project_document(tmp_path):
    store = store_for(tmp_path, tmp_path)
    path = store.amend(ConfigAmendment())
    assert path == store.path
    assert Path(path).read_text() == ""


def test_amend_replaces_resources_and_matching_environment(tmp_path):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text("cpus 1\nmemory 1G\nenv MODE=old\nenv KEEP=yes\n")

    store.amend(
        ConfigAmendment(
            cpus="4",
            memory="8G",
            environment=(("MODE", "new"),),
        )
    )

    assert path.read_text() == (
        "env KEEP=yes\ncpus 4\nmemory 8G\nenv MODE=new\n"
    )


def test_tls_bypass_loads_merges_and_saves_without_duplicates(tmp_path):
    store = store_for(tmp_path, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text("tls-bypass *.Internal.example\n")
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text("tls-bypass api.example.com\n")

    assert store.load().tls_bypass == ("*.internal.example", "api.example.com")

    store.amend(ConfigAmendment(tls_bypass=("api.example.com", "cdn.example.com")))

    assert path.read_text() == (
        "tls-bypass api.example.com\ntls-bypass cdn.example.com\n"
    )

    path.write_text("tls-bypass not a host\n")
    with pytest.raises(InfrastructureFailure, match=r"config:1: 'tls-bypass'"):
        store.load()


@pytest.mark.parametrize(("value", "directive"), ((True, "autostop"), (False, "keepalive")))
def test_amend_lifecycle_is_idempotent_and_project_only(
    tmp_path, value, directive
):
    store = store_for(tmp_path, tmp_path)
    global_path = Path(store.global_path)
    global_path.parent.mkdir(parents=True)
    global_path.write_text("# global\n")

    store.amend(ConfigAmendment(autostop=value))
    store.amend(ConfigAmendment(autostop=value))

    assert global_path.read_text() == "# global\n"
    assert Path(store.path).read_text() == f"{directive}\n"


def test_amend_preserves_unmentioned_template_and_replaces_without_duplicates(
    tmp_path,
):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text("# keep\ntemplate old\n")

    store.amend(ConfigAmendment(cpus="2"))
    assert path.read_text() == "# keep\ntemplate old\ncpus 2\n"

    store.amend(ConfigAmendment(template="new environment"))
    assert path.read_text() == "# keep\ncpus 2\ntemplate new environment\n"
    assert store.load().template == "new environment"


@pytest.mark.parametrize(
    "selector",
    [
        "",
        " leading",
        "trailing ",
        "line\rbreak",
        "line\nbreak",
        "nul\x00byte",
        "vertical\vtab",
    ],
)
def test_amend_rejects_non_round_trippable_template_before_mutating_document(
    tmp_path, selector
):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    original = b"# preserve exact bytes\r\ncpus 2\r\n"
    path.write_bytes(original)

    with pytest.raises(InfrastructureFailure, match="template"):
        store.amend(ConfigAmendment(template=selector))

    assert path.read_bytes() == original


def test_config_document_identity_is_not_runtime_coverage(tmp_path):
    store = store_for(tmp_path, tmp_path)
    child = tmp_path / "root" / "child"
    assert store.document_identity("root/../root/child") == str(child)
    assert not hasattr(store, "is_covered")


def test_docker_storage_config_uses_project_over_global_precedence(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    store = store_for(project, tmp_path)
    Path(store.global_path).parent.mkdir(parents=True)
    Path(store.global_path).write_text(
        "root-size 12G\ndocker on\ndocker-size 40G\n"
    )
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        "root-size 20G\ndocker off\ndocker-size 50G\n"
    )

    document = store.load()

    assert document.root_size == "20G"
    assert document.docker == "off"
    assert document.docker_size == "50G"


@pytest.mark.parametrize(
    ("directive", "value", "fragment"),
    (
        ("root-size", "0G", "positive integer followed by M or G"),
        ("root-size", "20", "positive integer followed by M or G"),
        ("docker", "yes", "'auto', 'on', or 'off'"),
        ("docker-size", "-1G", "positive integer followed by M or G"),
    ),
)
def test_docker_storage_config_rejects_malformed_values_with_location(
    tmp_path, directive, value, fragment
):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text(f"{directive} {value}\n")

    with pytest.raises(InfrastructureFailure) as caught:
        store.load()

    assert caught.value.message.startswith(f"{path}:1:")
    assert fragment in caught.value.message


def test_docker_storage_amendment_replaces_only_explicit_values(tmp_path):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text("root-size 10G\ndocker auto\ndocker-size 30G\n")

    store.amend(ConfigAmendment(docker="on"))

    assert path.read_text() == (
        "root-size 10G\ndocker-size 30G\ndocker on\n"
    )

    store.amend(ConfigAmendment(root_size="20G", docker_size="50G"))
    assert path.read_text() == "docker on\nroot-size 20G\ndocker-size 50G\n"


def test_vnc_configuration_can_be_saved_overridden_and_inherited(tmp_path):
    store = store_for(tmp_path, tmp_path)
    global_path = Path(store.global_path)
    global_path.parent.mkdir(parents=True)
    global_path.write_text("vnc\n")

    assert store.load().vnc is True

    store.amend(ConfigAmendment(vnc=False))
    assert Path(store.path).read_text() == "no-vnc\n"
    assert store.load().vnc is False

    store.amend(ConfigAmendment(vnc=True))
    assert Path(store.path).read_text() == "vnc\n"
    assert store.load().vnc is True
