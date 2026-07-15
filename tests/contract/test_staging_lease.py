import stat
from pathlib import Path

import pytest

from bwrapwrap.errors import InfrastructureFailure
from bwrapwrap.models import Invocation
from bwrapwrap.preparation import CommandPreparer


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o700)
    return path


def _fixture(tmp_path, **overrides):
    source = _executable(tmp_path / "commands" / "agent")
    staging_parent = tmp_path / "staging"
    staging_parent.mkdir()
    arguments = {
        "canonicalize": lambda path: path,
        "is_covered": lambda _path: False,
        "environment": {
            "PATH": str(source.parent),
            "TMPDIR": str(staging_parent),
        },
        "token_factory": lambda: "lease-token",
    }
    arguments.update(overrides)
    preparer = CommandPreparer(**arguments)
    recipe = preparer.preview(
        Invocation(("agent", "argument with spaces", ""), str(tmp_path))
    )
    return source, staging_parent, preparer, recipe


def test_acquired_lease_realizes_exact_recipe_and_closes_idempotently(tmp_path):
    source, staging_parent, preparer, recipe = _fixture(tmp_path)

    lease = preparer.acquire(recipe)

    staged = Path(lease.invocation.argv[0])
    assert lease.invocation == recipe.invocation
    assert lease.projections == recipe.projections
    assert staged.read_text() == source.read_text()
    assert stat.S_IMODE(staged.stat().st_mode) == 0o755
    lease.close()
    lease.close()
    assert not staged.exists()
    assert list(staging_parent.iterdir()) == []


@pytest.mark.parametrize("failed_effect", ["directory", "copy", "chmod"])
def test_acquisition_rolls_back_directory_copy_and_chmod_faults(
    tmp_path, failed_effect
):
    def create_directory(path, mode):
        if failed_effect == "directory":
            raise OSError("directory fault")
        Path(path).mkdir(mode=mode)

    def copy_file(source, destination):
        if failed_effect == "copy":
            Path(destination).write_text("partial")
            raise OSError("copy fault")
        Path(destination).write_bytes(Path(source).read_bytes())

    def set_mode(path, mode):
        if failed_effect == "chmod":
            raise OSError("chmod fault")
        Path(path).chmod(mode)

    _source, staging_parent, preparer, recipe = _fixture(
        tmp_path,
        create_directory=create_directory,
        copy_file=copy_file,
        set_mode=set_mode,
    )

    with pytest.raises(InfrastructureFailure, match=f"{failed_effect} fault"):
        preparer.acquire(recipe)

    assert list(staging_parent.iterdir()) == []


@pytest.mark.parametrize("failed_window", ["directory", "copy", "chmod"])
def test_post_effect_pre_registration_fault_is_rolled_back(tmp_path, failed_window):
    observed = []

    def after_effect(effect, path):
        observed.append((effect, Path(path).exists()))
        if effect == failed_window:
            raise RuntimeError(f"after {effect}")

    _source, staging_parent, preparer, recipe = _fixture(
        tmp_path,
        after_effect=after_effect,
    )

    with pytest.raises(InfrastructureFailure, match=f"after {failed_window}"):
        preparer.acquire(recipe)

    assert (failed_window, True) in observed
    assert list(staging_parent.iterdir()) == []


def test_cleanup_failure_is_suppressed_and_double_close_does_not_repeat_it(tmp_path):
    cleanup_calls = []

    def fail_cleanup(path):
        cleanup_calls.append(path)
        raise OSError("cleanup fault")

    _source, _staging_parent, preparer, recipe = _fixture(
        tmp_path,
        remove_directory=fail_cleanup,
    )
    lease = preparer.acquire(recipe)

    lease.close()
    lease.close()

    assert cleanup_calls == [recipe.projections[0].source]


def test_rollback_preserves_original_failure_when_cleanup_also_fails(tmp_path):
    cleanup_calls = []

    def fail_copy(_source, _destination):
        raise OSError("primary copy fault")

    def fail_cleanup(path):
        cleanup_calls.append(path)
        raise OSError("secondary cleanup fault")

    _source, _staging_parent, preparer, recipe = _fixture(
        tmp_path,
        copy_file=fail_copy,
        remove_directory=fail_cleanup,
    )

    with pytest.raises(InfrastructureFailure, match="primary copy fault"):
        preparer.acquire(recipe)

    assert cleanup_calls == [recipe.projections[0].source]
