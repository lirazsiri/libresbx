"""Focused regression coverage for built-in agent authentication mounts."""

import os

import pytest

from libresbx.environment_templates import BUILTIN_TEMPLATE_IMAGES
from libresbx.microsandbox_backend import MicrosandboxPlan


def _argument_values(argv, option):
    return tuple(
        argv[index + 1]
        for index, argument in enumerate(argv[:-1])
        if argument == option
    )


@pytest.mark.parametrize(
    ("agent", "relative_auth"),
    (
        ("codex", ".codex/auth.json"),
        ("claude", ".claude/.credentials.json"),
    ),
)
def test_builtin_agent_auth_mount_does_not_precreate_owned_parent(
    tmp_path, agent, relative_auth
):
    host_home = tmp_path / "host-home"
    auth = host_home / relative_auth
    auth.parent.mkdir(parents=True)
    auth.write_text("fixture-token")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    plan = MicrosandboxPlan.build(
        str(workspace),
        (agent,),
        agent=agent,
        image=BUILTIN_TEMPLATE_IMAGES[agent],
        host_environment={"HOME": str(host_home)},
        cpus="1",
        memory="1G",
    )
    argv = plan.create_argv("/usr/bin/msb")
    guest_auth = f"/home/agent/{relative_auth}"

    assert f"{auth}:{guest_auth}" in _argument_values(argv, "--mount-file")
    assert os.path.dirname(guest_auth) not in _argument_values(argv, "--mkdir")


def test_other_read_write_file_mount_still_precreates_parent(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    shared = tmp_path / "shared" / "settings.json"
    shared.parent.mkdir()
    shared.write_text("fixture")

    plan = MicrosandboxPlan.build(
        str(workspace),
        binds=(str(shared),),
    )
    argv = plan.create_argv("/usr/bin/msb")

    assert str(shared.parent) in _argument_values(argv, "--mkdir")
    assert f"{shared}:{shared}" in _argument_values(argv, "--mount-file")
