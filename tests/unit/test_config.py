from pathlib import Path

import pytest

from libresbx.config import ConfigAmendment, ConfigDocument, ConfigStore
from libresbx.errors import InfrastructureFailure, OutputStream


def test_absent_document_loads_empty(tmp_path):
    assert ConfigStore(str(tmp_path)).load() == ConfigDocument()


def test_load_preserves_order_duplicates_and_document_relative_identity(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    relative = tmp_path / "relative"
    relative.mkdir()
    (tmp_path / ".libresbx").write_text(
        "# retained comment\n\nno-net\nptrace\n"
        "bind relative\nbind ./relative\nro-bind ~/shared\n"
    )

    document = ConfigStore(str(tmp_path)).load()

    assert document == ConfigDocument(
        net=False,
        ptrace=True,
        binds=(str(relative), str(relative)),
        ro_binds=(str(home / "shared"),),
    )


def test_loads_kvm_backend_resources_and_environment(tmp_path):
    (tmp_path / ".libresbx").write_text(
        "kvm\ncpus 4\nmemory 8G\nenv MODE=development\nenv EMPTY=\n"
    )

    document = ConfigStore(str(tmp_path)).load()

    assert document.backend == "kvm"
    assert document.cpus == "4"
    assert document.memory == "8G"
    assert document.environment == (("MODE", "development"), ("EMPTY", ""))


def test_loads_one_opaque_template_selector(tmp_path):
    (tmp_path / ".libresbx").write_text("template ./templates/dev environment\n")

    document = ConfigStore(str(tmp_path)).load()

    assert document.template == "./templates/dev environment"


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("bogus /tmp\n", "unknown directive 'bogus'"),
        ("bind\n", "'bind' requires a PATH argument"),
        ("kvm\nbwrap\n", "mutually exclusive"),
        ("env TOKEN\n", "'env' requires a NAME=VALUE argument"),
        ("template\n", "'template' requires a SELECTOR argument"),
        ("template first\ntemplate second\n", "'template' may appear only once"),
    ],
)
def test_load_raises_one_structured_failure_for_invalid_documents(
    tmp_path, text, fragment
):
    path = tmp_path / ".libresbx"
    path.write_text(text)

    with pytest.raises(InfrastructureFailure) as caught:
        ConfigStore(str(tmp_path)).load()

    assert fragment in caught.value.message
    assert caught.value.stream is OutputStream.STDERR
    assert caught.value.exit_code == 1
    assert str(path) in caught.value.message


def test_amend_adds_no_net_and_deduplicates_by_identity(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    config = tmp_path / ".libresbx"
    config.write_text("# keep\nptrace\nbind first\n")
    store = ConfigStore(str(tmp_path))

    result = store.amend(
        ConfigAmendment(
            net=False,
            binds=(str(first), "./first"),
            ro_binds=(str(second),),
        )
    )

    assert result == str(config)
    assert config.read_text() == (
        "# keep\nptrace\nbind first\nno-net\n" f"ro-bind {second}\n"
    )


def test_amend_empty_creates_an_empty_document(tmp_path):
    path = ConfigStore(str(tmp_path)).amend(ConfigAmendment())
    assert Path(path).read_text() == ""


def test_amend_replaces_backend_resources_and_matching_environment(tmp_path):
    path = tmp_path / ".libresbx"
    path.write_text("bwrap\ncpus 1\nmemory 1G\nenv MODE=old\nenv KEEP=yes\n")

    ConfigStore(str(tmp_path)).amend(
        ConfigAmendment(
            backend="kvm",
            cpus="4",
            memory="8G",
            environment=(("MODE", "new"),),
        )
    )

    assert path.read_text() == (
        "env KEEP=yes\nkvm\ncpus 4\nmemory 8G\nenv MODE=new\n"
    )


def test_amend_preserves_unmentioned_template_and_replaces_without_duplicates(
    tmp_path,
):
    path = tmp_path / ".libresbx"
    path.write_text("# keep\ntemplate old\n")
    store = ConfigStore(str(tmp_path))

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
    path = tmp_path / ".libresbx"
    original = b"# preserve exact bytes\r\ncpus 2\r\n"
    path.write_bytes(original)

    with pytest.raises(InfrastructureFailure, match="template"):
        ConfigStore(str(tmp_path)).amend(ConfigAmendment(template=selector))

    assert path.read_bytes() == original


def test_config_document_identity_is_not_runtime_coverage(tmp_path):
    store = ConfigStore(str(tmp_path))
    child = tmp_path / "root" / "child"
    assert store.document_identity("root/../root/child") == str(child)
    assert not hasattr(store, "is_covered")
