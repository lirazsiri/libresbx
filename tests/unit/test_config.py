from pathlib import Path

import pytest

from libresbx.config import (
    ConfigAmendment,
    ConfigDocument,
    ConfigStore,
    SyncHook,
    SyncHookProvenance,
    encode_project_path,
    validate_guest_relative_file,
)
from libresbx.errors import InfrastructureFailure, OutputStream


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


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def test_sync_hooks_replace_global_slots_then_append_or_suppress_with_provenance(
    tmp_path,
):
    project = tmp_path / "project"
    project.mkdir()
    store = store_for(project, tmp_path)
    global_path = Path(store.global_path)
    global_path.parent.mkdir(parents=True)
    global_path.write_text(
        "sync-hook first /global/first .state/first.db\n"
        "sync-hook second /global/second .state/second.db\n"
        "sync-hook third /global/third .state/third.db\n"
    )
    project_path = Path(store.path)
    project_path.parent.mkdir(parents=True)
    project_path.write_text(
        "sync-hook second /project/replacement data/replacement.db\n"
        "no-sync-hook first\n"
        "sync-hook appended /project/appended data/new.db\n"
    )

    assert store.load().sync_hooks == (
        SyncHook(
            "second",
            "/project/replacement",
            "data/replacement.db",
            SyncHookProvenance(str(project_path), 1),
        ),
        SyncHook(
            "third",
            "/global/third",
            ".state/third.db",
            SyncHookProvenance(str(global_path), 3),
        ),
        SyncHook(
            "appended",
            "/project/appended",
            "data/new.db",
            SyncHookProvenance(str(project_path), 3),
        ),
    )


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("sync-hook\n", "requires exactly"),
        ("sync-hook Upper /bin/true state\n", "requires exactly"),
        ("sync-hook name relative state\n", "must be absolute"),
        ("sync-hook name /bin/true /absolute\n", "must be relative"),
        ("sync-hook name /bin/true a//b\n", "normalized POSIX"),
        ("sync-hook name /bin/true a/./b\n", "normalized POSIX"),
        ("sync-hook name /bin/true a/../b\n", "normalized POSIX"),
        ("sync-hook name /bin/true trailing/\n", "normalized POSIX"),
        ("sync-hook name /bin/true file extra\n", "requires exactly"),
        ("no-sync-hook missing extra\n", "exactly one"),
        ("sync-hook same /bin/true one\nno-sync-hook same\n", "more than once"),
    ],
)
def test_sync_hook_grammar_and_document_duplicates_are_config_errors(
    tmp_path, text, fragment
):
    store = store_for(tmp_path, tmp_path)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text(text)

    with pytest.raises(InfrastructureFailure, match=fragment):
        store.load()


def test_no_sync_hook_is_project_only_and_must_name_a_global_slot(tmp_path):
    store = store_for(tmp_path, tmp_path)
    global_path = Path(store.global_path)
    global_path.parent.mkdir(parents=True)
    global_path.write_text("no-sync-hook absent\n")

    with pytest.raises(InfrastructureFailure, match="only in project"):
        store.load()

    global_path.write_text("")
    project_path = Path(store.path)
    project_path.parent.mkdir(parents=True)
    project_path.write_text("no-sync-hook absent\n")
    with pytest.raises(InfrastructureFailure, match="undefined global"):
        store.load()


@pytest.mark.parametrize(
    "value",
    ["state.db", ".genie/genie.db", "a-b/c_d", "backslash\\is-a-posix-name"],
)
def test_guest_relative_file_accepts_normalized_posix_relative_names(value):
    assert validate_guest_relative_file(value) == value


def test_fresh_target_loading_uses_target_project_not_invocation_project(tmp_path):
    invocation = tmp_path / "invocation"
    target = tmp_path / "target"
    invocation.mkdir()
    target.mkdir()
    store = store_for(invocation, tmp_path)
    target_store = store_for(target, tmp_path)
    executable = _executable(target / "trusted-hook")
    Path(target_store.path).parent.mkdir(parents=True)
    Path(target_store.path).write_text(
        f"sync-hook target {executable} .genie/genie.db\n"
    )

    loaded = store.load_for_synchronization(str(target))

    assert loaded.sync_hooks[0].name == "target"
    assert loaded.sync_hooks[0].provenance.path == target_store.path


def test_project_local_executable_is_trusted_without_active_writable_exposure(
    tmp_path,
):
    project = tmp_path / "project"
    project.mkdir()
    executable = _executable(project / "tools" / "sync")
    store = store_for(project, tmp_path)
    Path(store.path).parent.mkdir(parents=True)
    Path(store.path).write_text(
        f"sync-hook local {executable} .genie/genie.db\n"
    )

    assert store.load_for_synchronization().sync_hooks[0].executable == str(
        executable
    )


@pytest.mark.parametrize("authority", ["config", "executable", "symlink-target"])
def test_active_writable_exposure_rejects_config_or_executable_resolution(
    tmp_path, authority
):
    project = tmp_path / "project"
    project.mkdir()
    writable = tmp_path / "writable"
    writable.mkdir()
    store = store_for(project, tmp_path)
    executable = _executable(tmp_path / "trusted" / "sync")
    if authority == "executable":
        executable = _executable(writable / "sync")
    elif authority == "symlink-target":
        unsafe = _executable(writable / "sync")
        executable = tmp_path / "sync-link"
        executable.symlink_to(unsafe)
    path = Path(store.path)
    path.parent.mkdir(parents=True)
    path.write_text(f"sync-hook fixture {executable} state.db\n")
    exposures = (str(writable),)
    if authority == "config":
        exposures = (str(path.parent),)

    with pytest.raises(
        InfrastructureFailure,
        match="active guest-writable exposure",
    ):
        store.load_for_synchronization(writable_exposures=exposures)
