import os
import socket
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from libresbx.environment_templates import (
    ExecutionProfile,
    ProfileEnvironment,
    ResolvedTemplate,
    TemplateCopy,
    TemplateRun,
    effective_profiles,
    resolve_template,
    template_exists,
)
from libresbx.errors import InfrastructureFailure, OutputStream


IMAGE = "ubuntu@sha256:" + "a" * 64
OTHER_IMAGE = "ubuntu@sha256:" + "b" * 64


def resolve(path, *, cwd=None, home=None, xdg_config_home=None):
    path = Path(path)
    return resolve_template(
        str(path),
        cwd=str(path.parent if cwd is None else cwd),
        home=str(path.parent if home is None else home),
        xdg_config_home=(
            str(path.parent) if xdg_config_home is None else xdg_config_home
        ),
    )


def write_template(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    return path


def test_empty_and_comment_only_templates_are_immutable_plans(tmp_path):
    template = write_template(tmp_path / "empty", "\n# empty\n   # still empty\n")

    result = resolve(template)

    assert result == ResolvedTemplate(str(template), None, (), result.digest)
    assert len(result.digest) == 64
    with pytest.raises(FrozenInstanceError):
        result.image = IMAGE


def test_entrypoint_does_not_change_structural_digest(tmp_path):
    first = write_template(tmp_path / "first", 'ENTRYPOINT ["one"]\n')
    second = write_template(tmp_path / "second", 'ENTRYPOINT ["two"]\n')

    first_result = resolve(first)
    second_result = resolve(second)

    assert first_result.entrypoint == ("one",)
    assert second_result.entrypoint == ("two",)
    assert first_result.digest == second_result.digest


def test_shell_quotes_and_home_expansion(tmp_path):
    home = tmp_path / "explicit home"
    home.mkdir()
    home_source = home / "source file"
    home_source.write_text("home")
    template = write_template(
        tmp_path / "templates" / "quoted",
        'COPY "~/source file" "/guest/home file" # comment\n',
    )

    result = resolve(template, home=home)

    assert result.copies == (
        TemplateCopy(str(home_source), "/guest/home file", "file"),
    )


def test_relative_copy_sources_are_rejected_without_using_template_directory(tmp_path):
    template = write_template(tmp_path / "templates" / "dev", "COPY asset /guest\n")

    with pytest.raises(
        InfrastructureFailure,
        match=r"absolute host path or start with ~/",
    ) as caught:
        resolve(template)

    assert f"{template}:1" in caught.value.message


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('COPY "unterminated /guest\n', "invalid quoting"),
        ("copy source /guest\n", "unknown instruction"),
        ("RUN\n", "requires a nonempty"),
        ("FROM\n", "FROM requires exactly one"),
        (f"FROM {IMAGE} extra\n", "FROM requires exactly one"),
        ("COPY one\n", "COPY requires exactly"),
        ("COPY one /two extra\n", "COPY requires exactly"),
    ],
)
def test_malformed_grammar_has_source_located_failures(tmp_path, contents, message):
    template = write_template(tmp_path / "broken", contents)

    with pytest.raises(InfrastructureFailure, match=message) as caught:
        resolve(template)

    assert f"{template}:1" in caught.value.message
    assert caught.value.stream is OutputStream.STDERR


def test_from_is_optional_but_may_appear_only_once(tmp_path):
    template = write_template(tmp_path / "duplicate", f"FROM {IMAGE}\nFROM {IMAGE}\n")

    with pytest.raises(InfrastructureFailure, match="at most once") as caught:
        resolve(template)

    assert f"{template}:2" in caught.value.message


@pytest.mark.parametrize(
    "image",
    [
        "ubuntu:latest",
        "ubuntu@sha256:",
        "ubuntu@sha256:" + "a" * 63,
        "ubuntu@sha512:" + "a" * 64,
    ],
)
def test_from_requires_a_complete_sha256_pin(tmp_path, image):
    template = write_template(tmp_path / "unpinned", f"FROM {image}\n")

    with pytest.raises(InfrastructureFailure, match="pinned.*@sha256"):
        resolve(template)


def test_simple_selector_uses_injected_xdg_config_home(tmp_path):
    xdg = tmp_path / "xdg"
    template = write_template(xdg / "libresbx" / "templates" / "dev", "")

    result = resolve_template(
        "dev",
        cwd=str(tmp_path),
        home=str(tmp_path / "home"),
        xdg_config_home=str(xdg),
    )

    assert result.path == str(template)


def test_template_exists_uses_injected_paths_and_only_suppresses_absence(tmp_path):
    xdg = tmp_path / "xdg"
    template = write_template(xdg / "libresbx" / "templates" / "default", "")
    arguments = {
        "cwd": str(tmp_path),
        "home": str(tmp_path / "home"),
        "xdg_config_home": str(xdg),
    }

    assert template_exists("default", **arguments)
    template.unlink()
    assert not template_exists("default", **arguments)

    template.symlink_to(tmp_path / "missing")
    with pytest.raises(InfrastructureFailure, match="uses a symlink"):
        template_exists("default", **arguments)


@pytest.mark.parametrize("absent_xdg", [None, ""])
def test_simple_selector_falls_back_to_injected_home(tmp_path, absent_xdg):
    home = tmp_path / "home"
    template = write_template(
        home / ".config" / "libresbx" / "templates" / "dev", ""
    )

    result = resolve_template(
        "dev",
        cwd=str(tmp_path),
        home=str(home),
        xdg_config_home=absent_xdg,
    )

    assert result.path == str(template)


def test_absolute_and_dot_relative_selectors_resolve_directly(tmp_path):
    cwd = tmp_path / "work"
    template = write_template(cwd / "dev", "")
    arguments = {
        "cwd": str(cwd),
        "home": str(tmp_path / "home"),
        "xdg_config_home": str(tmp_path / "xdg"),
    }

    absolute = resolve_template(str(template), **arguments)
    relative = resolve_template("./dev", **arguments)

    assert absolute.path == relative.path == str(template)
    assert absolute.digest == relative.digest


@pytest.mark.parametrize("selector", ["dev.toml", "./dev.toml", "nested/dev", "../dev"])
def test_suffix_bearing_or_unsupported_selectors_fail_clearly(tmp_path, selector):
    with pytest.raises(InfrastructureFailure, match="selector"):
        resolve_template(
            selector,
            cwd=str(tmp_path),
            home=str(tmp_path),
            xdg_config_home=str(tmp_path),
        )


def test_missing_and_non_file_templates_fail_clearly(tmp_path):
    directory = tmp_path / "directory"
    directory.mkdir()

    with pytest.raises(InfrastructureFailure, match="does not exist"):
        resolve(tmp_path / "missing")
    with pytest.raises(InfrastructureFailure, match="not a regular file"):
        resolve(directory)


def test_resolution_uses_injected_paths_not_ambient_globals(tmp_path, monkeypatch):
    explicit_cwd = tmp_path / "explicit-cwd"
    explicit_home = tmp_path / "explicit-home"
    explicit_xdg = tmp_path / "explicit-xdg"
    relative_template = write_template(explicit_cwd / "relative", "")
    named_template = write_template(
        explicit_xdg / "libresbx" / "templates" / "named", ""
    )
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    monkeypatch.chdir(ambient)
    monkeypatch.setenv("HOME", str(ambient / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(ambient / "xdg"))

    relative = resolve_template(
        "./relative",
        cwd=str(explicit_cwd),
        home=str(explicit_home),
        xdg_config_home=str(explicit_xdg),
    )
    named = resolve_template(
        "named",
        cwd=str(explicit_cwd),
        home=str(explicit_home),
        xdg_config_home=str(explicit_xdg),
    )

    assert relative.path == str(relative_template)
    assert named.path == str(named_template)


def test_missing_copy_source_is_source_located(tmp_path):
    missing = tmp_path / "absent"
    template = write_template(
        tmp_path / "missing-copy", f'COPY "{missing}" /guest\n'
    )

    with pytest.raises(InfrastructureFailure, match="does not exist") as caught:
        resolve(template)

    assert f"{template}:1" in caught.value.message


def test_top_level_and_ancestor_source_symlinks_are_rejected(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "file").write_text("data")
    top_link = tmp_path / "top-link"
    top_link.symlink_to(real / "file")
    ancestor_link = tmp_path / "ancestor-link"
    ancestor_link.symlink_to(real, target_is_directory=True)
    top_template = write_template(tmp_path / "top", f'COPY "{top_link}" /top\n')
    ancestor_template = write_template(
        tmp_path / "ancestor", f'COPY "{ancestor_link / "file"}" /ancestor\n'
    )

    with pytest.raises(InfrastructureFailure, match="uses a symlink"):
        resolve(top_template)
    with pytest.raises(InfrastructureFailure, match="uses a symlink"):
        resolve(ancestor_template)


def test_nested_source_symlinks_are_rejected(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    target = tmp_path / "target"
    target.write_text("target")
    (source / "nested-link").symlink_to(target)
    template = write_template(tmp_path / "nested", f'COPY "{source}" /tree\n')

    with pytest.raises(InfrastructureFailure, match="tree contains a symlink"):
        resolve(template)


def test_template_and_template_ancestor_symlinks_are_rejected(tmp_path):
    real_dir = tmp_path / "real-templates"
    real_template = write_template(real_dir / "dev", "")
    template_link = tmp_path / "template-link"
    template_link.symlink_to(real_template)
    directory_link = tmp_path / "directory-link"
    directory_link.symlink_to(real_dir, target_is_directory=True)

    with pytest.raises(InfrastructureFailure, match="template uses a symlink"):
        resolve(template_link)
    with pytest.raises(InfrastructureFailure, match="template uses a symlink"):
        resolve(directory_link / "dev")


def test_devices_fifos_and_sockets_are_rejected_as_copy_sources(tmp_path):
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    socket_path = tmp_path / "socket"
    unix_socket = socket.socket(socket.AF_UNIX)
    unix_socket.bind(str(socket_path))
    templates = (
        write_template(tmp_path / "device", "COPY /dev/null /device\n"),
        write_template(tmp_path / "fifo-template", f'COPY "{fifo}" /fifo\n'),
        write_template(tmp_path / "socket-template", f'COPY "{socket_path}" /socket\n'),
    )
    try:
        for template in templates:
            with pytest.raises(InfrastructureFailure, match="regular file or directory"):
                resolve(template)
    finally:
        unix_socket.close()


def test_special_entries_nested_in_directories_are_rejected(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    os.mkfifo(source / "fifo")
    template = write_template(
        tmp_path / "nested-special", f'COPY "{source}" /tree\n'
    )

    with pytest.raises(InfrastructureFailure, match="special entry"):
        resolve(template)


def test_copy_destinations_must_be_absolute_and_are_normalized(tmp_path):
    source = tmp_path / "source"
    source.write_text("data")
    relative = write_template(
        tmp_path / "relative-destination", f'COPY "{source}" guest\n'
    )
    normalized = write_template(
        tmp_path / "normalized-destination",
        f'COPY "{source}" /guest/old/../new//file\n',
    )

    with pytest.raises(InfrastructureFailure, match="absolute guest path"):
        resolve(relative)
    assert resolve(normalized).copies[0].destination == "/guest/new/file"


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("/guest", "/guest"),
        ("/guest", "/guest/child"),
        ("/guest/child", "/guest"),
        ("/", "/guest"),
    ],
)
def test_equal_ancestor_and_nested_destinations_conflict(tmp_path, first, second):
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.write_text("one")
    two.write_text("two")
    template = write_template(
        tmp_path / "overlap",
        f'COPY "{one}" {first}\nCOPY "{two}" {second}\n',
    )

    with pytest.raises(InfrastructureFailure, match="overlaps"):
        resolve(template)


def test_file_and_directory_copy_kinds_are_explicit(tmp_path):
    source_file = tmp_path / "file"
    source_file.write_text("file")
    source_directory = tmp_path / "directory"
    source_directory.mkdir()
    (source_directory / "child").write_text("child")
    template = write_template(
        tmp_path / "kinds",
        f'COPY "{source_file}" /file\nCOPY "{source_directory}" /directory\n',
    )

    result = resolve(template)

    assert tuple(item.kind for item in result.copies) == ("file", "directory")


def test_digest_covers_top_level_source_kind(tmp_path):
    source = tmp_path / "source"
    source.write_text("")
    template = write_template(
        tmp_path / "source-kind", f'COPY "{source}" /source\n'
    )
    file_result = resolve(template)
    source.unlink()
    source.mkdir()

    directory_result = resolve(template)

    assert file_result.copies[0].kind == "file"
    assert directory_result.copies[0].kind == "directory"
    assert file_result.digest != directory_result.digest


def test_equivalent_semantics_reuse_digest_across_format_and_location(tmp_path):
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    for directory in (first_dir, second_dir):
        (directory / "one").write_text("one")
        (directory / "two").write_text("two")
        os.chmod(directory / "one", 0o640)
        os.chmod(directory / "two", 0o600)
    first = write_template(
        first_dir / "template",
        f'FROM {IMAGE}\nCOPY "{first_dir / "one"}" /one\n'
        f'COPY "{first_dir / "two"}" /two\n',
    )
    second = write_template(
        second_dir / "template",
        "# formatting and order do not change semantics\n"
        f'COPY "{second_dir / "two"}" "/two"\n'
        f"FROM ubuntu@sha256:{'A' * 64}\n"
        f'COPY "{second_dir / "one"}" /ignored/../one\n',
    )

    first_result = resolve(first)
    second_result = resolve(second)

    assert first_result.image == second_result.image == IMAGE
    assert first_result.digest == second_result.digest


def test_digest_changes_with_image_destination_bytes_permissions_and_tree(tmp_path):
    source = tmp_path / "tree"
    source.mkdir()
    child = source / "child"
    child.write_text("one")
    template = write_template(
        tmp_path / "digest", f'FROM {IMAGE}\nCOPY "{source}" /tree\n'
    )
    baseline = resolve(template).digest

    child.write_text("two")
    changed_bytes = resolve(template).digest
    child.write_text("one")
    os.chmod(child, 0o700)
    changed_mode = resolve(template).digest
    os.chmod(child, 0o644)
    child.rename(source / "renamed")
    changed_name = resolve(template).digest
    (source / "renamed").rename(child)
    template.write_text(f'FROM {IMAGE}\nCOPY "{source}" /elsewhere\n')
    changed_destination = resolve(template).digest
    template.write_text(f'FROM {OTHER_IMAGE}\nCOPY "{source}" /tree\n')
    changed_image = resolve(template).digest

    assert len(
        {
            baseline,
            changed_bytes,
            changed_mode,
            changed_name,
            changed_destination,
            changed_image,
        }
    ) == 6


def test_run_preserves_exact_shell_payload_and_source_lines(tmp_path):
    template = write_template(
        tmp_path / "runs",
        "  # ignored\n"
        "\tRUN   printf '%s' \"$HOME\" | sed 's/x/y/' # shell comment  \n"
        "RUN\techo second\t \n",
    )

    result = resolve(template)

    assert result.runs == (
        TemplateRun("printf '%s' \"$HOME\" | sed 's/x/y/' # shell comment  ", 2),
        TemplateRun("echo second\t ", 3),
    )


def test_run_rejects_nul_with_source_location(tmp_path):
    template = write_template(tmp_path / "nul-run", "# first\nRUN echo before\0after\n")

    with pytest.raises(InfrastructureFailure, match="NUL byte") as caught:
        resolve(template)

    assert f"{template}:2" in caught.value.message


def test_run_semantic_digest_ignores_indentation_and_separator_only(tmp_path):
    first = write_template(tmp_path / "first-run", "RUN echo hello  \n")
    second = write_template(tmp_path / "second-run", "  RUN\t  echo hello  \n")
    changed = write_template(tmp_path / "changed-run", "RUN echo hello \n")

    assert resolve(first).digest == resolve(second).digest
    assert resolve(first).digest != resolve(changed).digest


def test_profiles_overlay_builtins_and_normalize_environment(tmp_path):
    template = write_template(
        tmp_path / "profiles",
        'PROFILE codex ["/usr/local/bin/codex", "exec", "--json"]\n'
        'PROFILE_ENV codex EMPTY=\n'
        'PROFILE diagnostics ["/usr/local/bin/diagnose", "--compact"]\n'
        'PROFILE_ENV diagnostics "MODE=quick check"\n',
    )

    result = resolve(template)
    profiles = {item.name: item for item in effective_profiles(result)}

    assert profiles["codex"] == ExecutionProfile(
        "codex",
        ("/usr/local/bin/codex", "exec", "--json"),
        (ProfileEnvironment("EMPTY", "", 2),),
        1,
    )
    assert profiles["claude"].argv == ("claude",)
    assert profiles["diagnostics"].environment == (
        ProfileEnvironment("MODE", "quick check", 4),
    )


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ('PROFILE Bad ["echo"]\n', "profile name"),
        ('PROFILE tool []\n', "nonempty JSON array"),
        ('PROFILE tool ["echo", 1]\n', "nonempty JSON array"),
        ('PROFILE tool ["echo"] trailing\n', "invalid JSON"),
        ('PROFILE tool ["echo"]\nPROFILE tool ["other"]\n', "at most once"),
        ('PROFILE_ENV later KEY=value\nPROFILE later ["echo"]\n', "forward profile"),
        ('PROFILE tool ["echo"]\nPROFILE_ENV tool 1BAD=value\n', "invalid environment name"),
        (
            'PROFILE tool ["echo"]\nPROFILE_ENV tool KEY=one\n'
            'PROFILE_ENV tool KEY=two\n',
            "duplicates",
        ),
    ],
)
def test_profile_validation_is_source_located(tmp_path, contents, message):
    template = write_template(tmp_path / "bad-profile", contents)

    with pytest.raises(InfrastructureFailure, match=message) as caught:
        resolve(template)

    assert str(template) in caught.value.message


def test_profile_environment_value_is_hashed_but_never_echoed_in_errors(tmp_path):
    template = write_template(
        tmp_path / "profile-secret",
        'PROFILE_ENV codex TOKEN=literal-secret\n',
    )
    first = resolve(template)
    template.write_text('PROFILE_ENV codex TOKEN=other-secret\n')
    second = resolve(template)

    assert first.digest != second.digest

    template.write_text(
        'PROFILE_ENV codex TOKEN=literal-secret\n'
        'PROFILE_ENV codex TOKEN=other-secret\n'
    )
    with pytest.raises(InfrastructureFailure) as caught:
        resolve(template)
    assert "literal-secret" not in caught.value.message
    assert "other-secret" not in caught.value.message
