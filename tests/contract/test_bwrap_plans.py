from bwrapwrap.bwrap_backend import BwrapPlan, format_dry_run
from bwrapwrap.models import (
    ExistenceBehavior,
    Invocation,
    IsolationPolicy,
    ProjectionIntent,
    ProjectionLayer,
    ProjectionMode,
    ProjectionOrigin,
    ProjectionPlan,
)


STATIC_PREFIX = (
    "--ro-bind", "/usr", "/usr",
    "--ro-bind", "/lib", "/lib",
    "--ro-bind", "/lib64", "/lib64",
    "--ro-bind", "/bin", "/bin",
    "--ro-bind", "/sbin", "/sbin",
    "--ro-bind", "/etc/alternatives", "/etc/alternatives",
    "--ro-bind", "/etc/fonts", "/etc/fonts",
    "--ro-bind", "/etc/ssl", "/etc/ssl",
    "--ro-bind", "/etc/ca-certificates", "/etc/ca-certificates",
    "--ro-bind-try", "/etc/resolv.conf", "/etc/resolv.conf",
    "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve",
    "--ro-bind-try", "/var/run/NetworkManager", "/var/run/NetworkManager",
    "--ro-bind-try", "/etc/hosts", "/etc/hosts",
    "--proc", "/proc",
    "--dev", "/dev",
    "--tmpfs", "/tmp",
)


def projection(
    source,
    *,
    destination=None,
    mode=ProjectionMode.READ_ONLY,
    layer=ProjectionLayer.TOOLCHAIN,
    existence=ExistenceBehavior.OMIT,
):
    return ProjectionIntent(
        source=str(source),
        destination=str(source if destination is None else destination),
        mode=mode,
        layer=layer,
        origin=ProjectionOrigin("supplied-fixture"),
        existence=existence,
    )


def build(tmp_path, *, policy=None, projections=()):
    cwd = str(tmp_path / "project")
    home = str(tmp_path / "home")
    return BwrapPlan.build(
        Invocation(("agent", "argument with spaces", ""), cwd),
        IsolationPolicy() if policy is None else policy,
        ProjectionPlan(tuple(projections)),
        home=home,
        sandbox_path=f"{cwd}/bin:{home}/.cargo/bin:/usr/local/bin:/usr/bin:/bin",
        executable="/usr/bin/bwrap",
    )


def test_default_supplied_input_plan_matches_characterized_token_array(tmp_path):
    plan = build(tmp_path)
    cwd = str(tmp_path / "project")
    home = str(tmp_path / "home")

    assert plan.argv == (
        "/usr/bin/bwrap",
        *STATIC_PREFIX,
        "--unshare-all", "--unshare-net",
        "--hostname", "sandbox",
        "--bind", cwd, cwd,
        "--chdir", cwd,
        "--setenv", "HOME", home,
        "--setenv", "PATH",
        f"{cwd}/bin:{home}/.cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "agent", "argument with spaces", "",
    )


def test_network_and_ptrace_match_characterized_order(tmp_path):
    plan = build(tmp_path, policy=IsolationPolicy(network=True, ptrace=True))

    namespace = plan.argv.index("--unshare-all")
    assert plan.argv[namespace - 2:namespace + 2] == (
        "--cap-add", "CAP_SYS_PTRACE", "--unshare-all", "--share-net"
    )
    assert "--unshare-net" not in plan.argv


def test_projection_layers_match_existing_agent_toolchain_path_user_hidden_order(
    tmp_path,
):
    cwd = str(tmp_path / "project")
    home = str(tmp_path / "home")
    values = {
        "agent": projection(
            tmp_path / "agent-state",
            mode=ProjectionMode.READ_WRITE,
            layer=ProjectionLayer.AGENT,
        ),
        "toolchain": projection(
            tmp_path / "toolchain", layer=ProjectionLayer.TOOLCHAIN
        ),
        "environment": projection(
            tmp_path / "external-bin",
            layer=ProjectionLayer.ENVIRONMENT_PATH,
            existence=ExistenceBehavior.KEEP,
        ),
        "command": projection(
            tmp_path / "sandbox-staging.known", layer=ProjectionLayer.COMMAND
        ),
        "user-rw": projection(
            tmp_path / "user-rw",
            mode=ProjectionMode.READ_WRITE,
            layer=ProjectionLayer.USER_READ_WRITE,
        ),
        "user-ro": projection(
            tmp_path / "user-ro", layer=ProjectionLayer.USER_READ_ONLY
        ),
        "hidden": projection(
            "/dev/null",
            destination=tmp_path / "project" / ".bwrapwrap",
            layer=ProjectionLayer.HIDDEN,
        ),
    }

    plan = build(tmp_path, projections=tuple(reversed(tuple(values.values()))))

    assert plan.argv == (
        "/usr/bin/bwrap",
        *STATIC_PREFIX,
        "--unshare-all", "--unshare-net",
        "--hostname", "sandbox",
        "--bind", cwd, cwd,
        "--chdir", cwd,
        "--bind", values["agent"].source, values["agent"].destination,
        "--ro-bind", values["toolchain"].source, values["toolchain"].destination,
        "--setenv", "HOME", home,
        "--ro-bind-try", values["environment"].source,
        values["environment"].destination,
        "--ro-bind", values["command"].source, values["command"].destination,
        "--setenv", "PATH",
        f"{cwd}/bin:{home}/.cargo/bin:/usr/local/bin:/usr/bin:/bin",
        "--bind", values["user-rw"].source, values["user-rw"].destination,
        "--ro-bind", values["user-ro"].source, values["user-ro"].destination,
        "--ro-bind", "/dev/null", str(tmp_path / "project" / ".bwrapwrap"),
        "agent", "argument with spaces", "",
    )


def test_duplicate_and_conflicting_user_binds_remain_exact_and_ordered(tmp_path):
    shared = tmp_path / "shared"
    plans = (
        projection(
            shared,
            mode=ProjectionMode.READ_WRITE,
            layer=ProjectionLayer.USER_READ_WRITE,
        ),
        projection(
            shared,
            mode=ProjectionMode.READ_WRITE,
            layer=ProjectionLayer.USER_READ_WRITE,
        ),
        projection(shared, layer=ProjectionLayer.USER_READ_ONLY),
    )

    argv = build(tmp_path, projections=plans).argv

    assert argv.count(str(shared)) == 6
    first_rw = argv.index("--bind", argv.index("--setenv", argv.index("--setenv") + 1))
    assert argv[first_rw:first_rw + 9] == (
        "--bind", str(shared), str(shared),
        "--bind", str(shared), str(shared),
        "--ro-bind", str(shared), str(shared),
    )


def test_compatibility_presentation_is_separate_from_exact_tokens(tmp_path):
    plan = build(tmp_path)

    assert format_dry_run(plan) == " ".join(plan.argv)
    assert format_dry_run(plan).endswith("agent argument with spaces ")
