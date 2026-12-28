"""Executable ownership and dependency rules for the planned module split."""

import ast
from pathlib import Path

import pytest

from test_real_microsandbox_host_paste import (
    _guest_agent_source,
    _raise_primary_or_cleanup,
)


PACKAGE = Path(__file__).parents[1] / "src" / "libresbx"
PLANNED_MODULES = {
    "__init__",
    "darwin_processes",
    "windows_host",
    "windows_terminal",
    "opencode_credentials",
    "agent_cache",
    "errors",
    "models",
    "host_agents",
    "host_paste",
    "codex_credentials",
    "claude_credentials",
    "environment_templates",
    "config",
    "git_return",
    "synchronization",
    "sync_client",
    "microsandbox_backend",
    "sessions",
    "local_sessions",
    "dtach_payload",
    "port_forwards",
    "port_forward_helper",
    "sbx_compat",
    "updates",
    "vnc",
    "cli",
}
LEGAL_IMPORTS = {
    "__init__": set(),
    "darwin_processes": set(),
    "windows_host": set(),
    "windows_terminal": set(),
    "opencode_credentials": {"host_agents"},
    "agent_cache": {"host_agents", "windows_host"},
    "errors": set(),
    "models": set(),
    # Optional host-agent discovery is isolated behind injected host seams.
    "host_agents": {"darwin_processes", "windows_host"},
    # Host clipboard collection and PTY relay stay behind injected host seams.
    "host_paste": {"windows_host", "windows_terminal"},
    # Host Codex OAuth handling is isolated behind injected host seams.
    "codex_credentials": {"windows_host"},
    # Host Claude OAuth handling is isolated behind injected host seams.
    "claude_credentials": {"windows_host"},
    # Flat template resolution is an independently usable planning boundary.
    "environment_templates": {"codex_credentials", "errors", "vnc"},
    "config": {"errors", "models"},
    # Git return owns discovery/state policy and has no runtime-adapter dependency.
    "git_return": {"darwin_processes", "windows_host"},
    # Hook execution owns only host process supervision and immutable outcomes.
    "synchronization": {"darwin_processes", "windows_host", "errors", "models"},
    # The optional Python binding is process-only and driver-neutral.
    "sync_client": set(),
    # The optional microVM adapter consumes resolved templates as immutable plans.
    "microsandbox_backend": {
        "windows_host",
        "opencode_credentials",
        "darwin_processes",
        "claude_credentials",
        "codex_credentials",
        "environment_templates",
        "errors",
        "git_return",
        "host_agents",
        "host_paste",
        "models",
        "sessions",
        "vnc",
    },
    # Detachable-session state and selection are provider-neutral.
    "sessions": {"models"},
    # The local adapter owns dtach, PTY, and Microsandbox transport mechanics.
    "local_sessions": {"darwin_processes", "windows_terminal", "dtach_payload", "host_paste", "models", "sessions"},
    # Bundled executable resolution is an independent package-data boundary.
    "dtach_payload": set(),
    # Port publishing owns host state and process supervision, not provider policy.
    "port_forwards": {"darwin_processes", "windows_host", "errors", "sessions"},
    # The installed worker consumes only its authoritative forwarding contract.
    "port_forward_helper": {"port_forwards", "windows_host"},
    # Compatibility owns only argv/help records and local workspace validation.
    # Provider processes and state inspection stay in microsandbox_backend.
    "sbx_compat": set(),
    "updates": {"windows_host"},
    "vnc": set(),
    "cli": PLANNED_MODULES - {"__init__", "cli"},
}

NORMALIZATION_API_ALIASES = {
    "os.path.abspath": "os.path.abspath",
    "os.path.commonpath": "os.path.commonpath",
    "os.path.expanduser": "os.path.expanduser",
    "os.path.normpath": "os.path.normpath",
    "os.path.realpath": "os.path.realpath",
    "posixpath.realpath": "os.path.realpath",
    "posixpath.normpath": "posixpath.normpath",
    "posixpath.commonpath": "posixpath.commonpath",
    "pathlib.Path().absolute": "pathlib.Path().absolute",
    "pathlib.Path().expanduser": "pathlib.Path().expanduser",
    "pathlib.Path().resolve": "pathlib.Path().resolve",
}


def test_real_host_paste_harness_uses_compatible_owned_cleanup():
    source = (
        Path(__file__).with_name("test_real_microsandbox_host_paste.py").read_text()
    )

    assert ".add_note(" not in source
    assert "os.kill(os.getpid(), signal.SIGTERM)" not in source


def test_primary_and_cleanup_failures_are_chained_without_exception_notes():
    primary = ValueError("primary fixture failure")
    with pytest.raises(AssertionError, match="cleanup also failed") as captured:
        _raise_primary_or_cleanup(
            primary,
            primary.__traceback__,
            "cleanup fixture failure",
        )
    assert captured.value.__cause__ is primary
    assert "primary fixture failure" in str(captured.value)
    assert "cleanup fixture failure" in str(captured.value)


def test_real_host_paste_generated_guest_source_compiles_with_errno_import():
    source = _guest_agent_source()

    compile(source, "<real-host-paste-guest>", "exec")
    assert "\nimport errno\n" in source


def test_detachable_force_design_states_same_uid_failure_boundary():
    root = Path(__file__).parents[1]
    design = (
        root
        / ".genie/brainstorms/provider-neutral-detachable-sessions/DESIGN.md"
    ).read_text()
    wish = (
        root / ".genie/wishes/provider-neutral-detachable-sessions/WISH.md"
    ).read_text()
    normalized_design = " ".join(design.split())
    normalized_wish = " ".join(wish.split())

    for document in (design, wish):
        assert "same-UID" in document
        assert "whole-sandbox" in document
        assert "per-session survival" in document
        assert "original" in document and "tree alive" in document
    assert "Effects never cross the selected sandbox" in normalized_design
    assert "sync/discard failure" in normalized_wish


def test_cloudflare_plan_has_quiescent_shutdown_governance():
    root = Path(__file__).parents[1]
    design = (
        root / ".genie/brainstorms/cloudflare-sandbox-backend/DESIGN.md"
    ).read_text(encoding="utf-8")
    wish = (root / ".genie/wishes/cloudflare-sandbox-backend/WISH.md").read_text(encoding="utf-8")
    normalized_design = " ".join(design.split())
    normalized_wish = " ".join(wish.split())

    assert "| **Status** | REVIEW REQUIRED |" in wish
    assert "all_processes_terminal" not in design
    assert "all_processes_terminal" not in wish
    for phrase in (
        "persistent supervisor's exact PID",
        "same-epoch credential installer",
        "executable mismatch blocks Restic",
        "32 per session",
        "256 per sandbox",
        "Final image tests",
    ):
        assert phrase in normalized_wish, phrase
    for phrase in (
        "persistent image-owned `CMD` supervisor",
        "PID, start time, and immutable image executable",
        "same-epoch credential installer",
        "null or unknown after receipt-only recovery",
    ):
        assert phrase in normalized_design, phrase
    assert "trigger,\n  and trigger" not in wish
    assert "live\n  live terminal" not in wish
NORMALIZATION_OWNERS = frozenset(
    {
        ("updates", "_managed_install", "pathlib.Path().resolve"),
        ("config", "ConfigStore.document_identity", "os.path.expanduser"),
        ("config", "ConfigStore.document_identity", "os.path.realpath"),
        ("config", "ConfigStore.__init__", "os.path.realpath"),
        (
            "environment_templates",
            "_normalize_host_path",
            "os.path.normpath",
        ),
        (
            "environment_templates",
            "_normalize_destination",
            "posixpath.normpath",
        ),
        (
            "environment_templates",
            "_resolve_builtin_state",
            "os.path.realpath",
        ),
        (
            "environment_templates",
            "codex_oauth_facade_template",
            "posixpath.normpath",
        ),
        (
            "microsandbox_backend",
            "_paths_overlap",
            "posixpath.commonpath",
        ),
        (
            "microsandbox_backend",
            "_plan_workspace_parent_ownership",
            "posixpath.commonpath",
        ),
        ("git_return", "plan_workspace", "os.path.realpath"),
        ("git_return", "source_repository_lock", "os.path.realpath"),
        ("git_return", "_discover_worktree_location", "os.path.realpath"),
        ("git_return", "discover_repository", "os.path.realpath"),
        ("git_return", "GuestGitTransport", "os.path.abspath"),
        ("git_return", "_validate_sync_state", "os.path.realpath"),
        ("git_return", "StateLayout.from_environment", "os.path.normpath"),
        ("git_return", "_validate_state_directory_chain", "os.path.normpath"),
        ("git_return", "_has_git_marker", "os.path.realpath"),
        ("git_return", "_resolved_git_path", "os.path.realpath"),
        ("git_return", "_within", "os.path.commonpath"),
        (
            "host_agents",
            "_official_codex_target",
            "os.path.commonpath",
        ),
        (
            "microsandbox_backend",
            "MicrosandboxPlan.build",
            "os.path.realpath",
        ),
        (
            "microsandbox_backend",
            "execute_provider_command",
            "os.path.realpath",
        ),
        ("sessions", "SandboxRecord.__post_init__", "os.path.realpath"),
        ("sessions", "normalize_sandbox_selector", "os.path.realpath"),
        ("sessions", "resolve_singular_sandbox", "os.path.realpath"),
        ("sessions", "resolve_ports_sandbox", "os.path.realpath"),
        ("port_forwards", "effective_msb_home", "os.path.abspath"),
        ("port_forwards", "effective_msb_home", "os.path.realpath"),
        ("port_forwards", "forwarding_root", "os.path.normpath"),
        (
            "sessions",
            "SessionApplication._resolve_bare_attach_sandbox",
            "os.path.realpath",
        ),
        (
            "microsandbox_backend",
            "_path_is_within",
            "os.path.commonpath",
        ),
        (
            "microsandbox_backend",
            "admit_microsandbox_sync_hook_driver",
            "os.path.realpath",
        ),
        (
            "microsandbox_backend",
            "_write_microsandbox_guest_exec",
            "os.path.realpath",
        ),
        (
            "synchronization",
            "reject_guest_writable_paths",
            "os.path.normpath",
        ),
        (
            "synchronization",
            "reject_guest_writable_paths",
            "os.path.realpath",
        ),
        (
            "synchronization",
            "_path_authority_chain",
            "os.path.normpath",
        ),
        (
            "synchronization",
            "_path_authority_chain",
            "os.path.realpath",
        ),
        (
            "synchronization",
            "run_sync_hooks",
            "os.path.realpath",
        ),
        (
            "synchronization",
            "_path_is_within",
            "os.path.commonpath",
        ),
        ("sbx_compat", "resolve_workspace", "os.path.realpath"),
    }
)

def _module_name(path, package=PACKAGE):
    relative = path.relative_to(package).with_suffix("")
    parts = relative.parts
    if parts[-1] == "__init__":
        return ".".join(parts[:-1]) or "__init__"
    return ".".join(parts)


def source_modules(package=PACKAGE):
    modules = {}
    for path in package.rglob("*.py"):
        module = _module_name(path, package)
        if module in modules:
            raise AssertionError(f"duplicate source module identity: {module}")
        modules[module] = path
    return modules


def _module_package(path, module):
    if path.name == "__init__.py":
        return "" if module == "__init__" else module
    return module.rpartition(".")[0]


def _import_base(node, package=""):
    if node.level:
        parts = ["libresbx", *(package.split(".") if package else ())]
        remove = node.level - 1
        if remove:
            parts = parts[:-remove]
        if node.module:
            parts.extend(node.module.split("."))
        return ".".join(parts)
    return node.module or ""


class _QualifiedUseVisitor(ast.NodeVisitor):
    """Resolve ordinary import and assignment aliases for static ownership checks."""

    def __init__(self, package=""):
        self._bindings = [{}]
        self._scope = []
        self._package = package
        self.calls = []
        self.references = []

    @property
    def scope(self):
        return ".".join(self._scope) if self._scope else "<module>"

    def resolve(self, node):
        if isinstance(node, ast.Name):
            for bindings in reversed(self._bindings):
                if node.id in bindings:
                    return bindings[node.id]
            return node.id
        if isinstance(node, ast.Attribute):
            base = self.resolve(node.value)
            return f"{base}.{node.attr}" if base else None
        if isinstance(node, ast.Call):
            function = self.resolve(node.func)
            if (
                function in {"getattr", "builtins.getattr"}
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
            ):
                target = self.resolve(node.args[0])
                return f"{target}.{node.args[1].value}" if target else None
            return f"{function}()" if function else None
        return None

    def _bind(self, name, qualified):
        self._bindings[-1][name] = qualified

    def visit_Import(self, node):
        for alias in node.names:
            if alias.asname:
                self._bind(alias.asname, alias.name)
            else:
                self._bind(alias.name.split(".", 1)[0], alias.name.split(".", 1)[0])

    def visit_ImportFrom(self, node):
        base = _import_base(node, self._package)
        for alias in node.names:
            if alias.name == "*":
                continue
            qualified = f"{base}.{alias.name}" if base else alias.name
            self._bind(alias.asname or alias.name, qualified)

    def visit_Assign(self, node):
        self.visit(node.value)
        qualified = self.resolve(node.value)
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._bind(target.id, qualified)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)
            if isinstance(node.target, ast.Name):
                self._bind(node.target.id, self.resolve(node.value))

    def visit_NamedExpr(self, node):
        self.visit(node.value)
        if isinstance(node.target, ast.Name):
            self._bind(node.target.id, self.resolve(node.value))

    def visit_Attribute(self, node):
        qualified = self.resolve(node)
        if qualified:
            self.references.append((self.scope, qualified, node))
        self.generic_visit(node)

    def visit_Call(self, node):
        qualified = self.resolve(node.func)
        if qualified:
            self.calls.append((self.scope, qualified, node))
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        for decorator in node.decorator_list:
            self.visit(decorator)
        for base in node.bases:
            self.visit(base)
        for keyword in node.keywords:
            self.visit(keyword.value)
        self._visit_body(node.name, {}, node.body)

    def visit_FunctionDef(self, node):
        for decorator in node.decorator_list:
            self.visit(decorator)

        positional = (*node.args.posonlyargs, *node.args.args)
        all_arguments = (*positional, *node.args.kwonlyargs)
        for argument in all_arguments:
            if argument.annotation is not None:
                self.visit(argument.annotation)
        for argument in (node.args.vararg, node.args.kwarg):
            if argument is not None and argument.annotation is not None:
                self.visit(argument.annotation)
        if node.returns is not None:
            self.visit(node.returns)

        bindings = {argument.arg: None for argument in all_arguments}
        if node.args.vararg:
            bindings[node.args.vararg.arg] = None
        if node.args.kwarg:
            bindings[node.args.kwarg.arg] = None

        for argument, default in zip(
            positional[-len(node.args.defaults) :],
            node.args.defaults,
        ):
            self.visit(default)
            bindings[argument.arg] = self.resolve(default)
        for argument, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
            if default is not None:
                self.visit(default)
                bindings[argument.arg] = self.resolve(default)

        self._visit_body(node.name, bindings, node.body)

    visit_AsyncFunctionDef = visit_FunctionDef

    def _visit_body(self, name, bindings, body):
        self._scope.append(name)
        self._bindings.append(bindings)
        for statement in body:
            self.visit(statement)
        self._bindings.pop()
        self._scope.pop()


def _qualified_uses(source, package=""):
    visitor = _QualifiedUseVisitor(package)
    visitor.visit(ast.parse(source))
    return visitor


def _module_from_qualified_name(qualified):
    if not qualified.startswith("libresbx."):
        return None
    relative = qualified.removeprefix("libresbx.")
    for candidate in sorted(PLANNED_MODULES, key=len, reverse=True):
        if relative == candidate or relative.startswith(f"{candidate}."):
            return candidate
    return None


def internal_imports_from_source(source, package=""):
    tree = ast.parse(source)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = _import_base(node, package)
            if base == "libresbx":
                imported.update(
                    alias.name for alias in node.names if alias.name in PLANNED_MODULES
                )
            else:
                module = _module_from_qualified_name(base)
                if module:
                    imported.add(module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                module = _module_from_qualified_name(alias.name)
                if module:
                    imported.add(module)

    uses = _qualified_uses(source, package)
    for _, qualified, _ in (*uses.references, *uses.calls):
        module = _module_from_qualified_name(qualified)
        if module:
            imported.add(module)
    for _, qualified, call in uses.calls:
        imported.update(_dynamic_internal_imports(qualified, call, uses))
    return imported


def _literal_module(value):
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        return None
    return _module_from_qualified_name(value.value)


def _dynamic_internal_imports(qualified, call, uses):
    if qualified in {
        "importlib.import_module",
        "__import__",
        "builtins.__import__",
    }:
        if call.args:
            module = _literal_module(call.args[0])
            return {module} if module else set()
        return set()
    if qualified in {"getattr", "builtins.getattr"} and len(call.args) >= 2:
        target = uses.resolve(call.args[0])
        attribute = call.args[1]
        if (
            target == "libresbx"
            and isinstance(attribute, ast.Constant)
            and attribute.value in PLANNED_MODULES
        ):
            return {attribute.value}
    return set()


def internal_imports(path, package_root=PACKAGE):
    module = _module_name(path, package_root)
    package = _module_package(path, module)
    return internal_imports_from_source(path.read_text(), package)


def _reachable(start, graph):
    visited = set()
    pending = list(graph[start])
    while pending:
        module = pending.pop()
        if module in visited:
            continue
        visited.add(module)
        pending.extend(graph.get(module, ()))
    return visited


def _graph_violations(graph):
    return {
        ("cycle", module, module)
        for module in PLANNED_MODULES
        if module in _reachable(module, graph)
    }


def _normalization_sites(module, source, package=""):
    sites = set()
    for scope, qualified, _ in _qualified_uses(source, package).calls:
        canonical = NORMALIZATION_API_ALIASES.get(qualified)
        if canonical:
            sites.add((module, scope, canonical))
    return sites


def test_every_source_module_is_predeclared():
    actual = set(source_modules())
    assert actual <= PLANNED_MODULES, f"unclassified source modules: {actual - PLANNED_MODULES}"


def test_superseded_staged_sync_interfaces_are_not_reachable():
    source = "\n".join(path.read_text() for path in source_modules().values())

    assert "PreparedSyncSession" not in source
    assert "GitByteTransport" not in source
    sync_client = (PACKAGE / "sync_client.py").read_text().lower()
    assert "microsandbox" not in sync_client
    assert "provider" not in sync_client
    assert set(LEGAL_IMPORTS) == PLANNED_MODULES


def test_nested_module_cannot_evade_any_architecture_scanner(tmp_path):
    package = tmp_path / "libresbx"
    nested_package = package / "drivers"
    nested_package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (nested_package / "__init__.py").write_text("")
    nested = nested_package / "kvm.py"
    nested.write_text(
        "import os\n"
        "from .. import cli\n"
        "from ..models import ProjectionMode\n"
        "def build():\n"
        "    os.path.realpath('/tmp')\n"
        "    return ProjectionMode.READ_ONLY\n"
    )

    discovered = source_modules(package)
    assert set(discovered) == {"__init__", "drivers", "drivers.kvm"}
    assert set(discovered) - PLANNED_MODULES == {"drivers", "drivers.kvm"}
    assert internal_imports(nested, package) == {"cli", "models"}
    source = nested.read_text()
    assert _normalization_sites("drivers.kvm", source, "drivers") == {
        ("drivers.kvm", "build", "os.path.realpath")
    }


def test_internal_imports_follow_the_complete_dependency_map():
    for module, path in source_modules().items():
        imports = internal_imports(path)
        illegal = imports - LEGAL_IMPORTS[module]
        assert not illegal, f"{module} has illegal internal imports: {sorted(illegal)}"
        assert "cli" not in imports, f"{module} imports through the CLI"


def test_environment_template_resolution_is_an_activated_isolated_boundary():
    template_path = PACKAGE / "environment_templates.py"
    source = template_path.read_text()
    imports = internal_imports(template_path)
    uses = _qualified_uses(source)
    calls = {qualified for _scope, qualified, _node in uses.calls}
    references = {qualified for _scope, qualified, _node in uses.references}

    assert imports == LEGAL_IMPORTS["environment_templates"]
    assert {
        "hashlib.sha256",
        "os.lstat",
        "os.open",
        "os.scandir",
        "posixpath.normpath",
        "shlex.split",
    } <= calls
    assert not (calls | references) & {
        "os.environ",
        "os.getenv",
        "os.getcwd",
        "os.path.expanduser",
        "pathlib.Path.cwd",
    }

    for consumer in ("config",):
        assert "environment_templates" not in internal_imports(
            PACKAGE / f"{consumer}.py"
        )
    for consumer in ("cli", "microsandbox_backend"):
        assert "environment_templates" in internal_imports(
            PACKAGE / f"{consumer}.py"
        )

    cli_calls = {
        qualified
        for _scope, qualified, _node in _qualified_uses(
            (PACKAGE / "cli.py").read_text()
        ).calls
    }
    assert "libresbx.environment_templates.resolve_template" in cli_calls
    assert not any(
        qualified.startswith("libresbx.environment_templates._")
        for qualified in cli_calls
    )


def test_import_classifier_handles_package_and_relative_alias_forms():
    assert internal_imports_from_source("from . import cli as entry\n") == {"cli"}
    assert internal_imports_from_source("from libresbx import cli as entry\n") == {
        "cli"
    }
    assert internal_imports_from_source(
        "import libresbx as package\npackage.cli.main()\n"
    ) == {"cli"}


def test_alias_import_mutations_are_rejected_by_direct_dependency_contract():
    mutations = (
        "from . import cli as entry\n",
        "from libresbx import cli as entry\n",
        "import libresbx as package\npackage.cli.main()\n",
    )
    for source in mutations:
        assert internal_imports_from_source(source) - LEGAL_IMPORTS["models"] == {
            "cli"
        }


def test_finite_dynamic_import_and_reflection_forms_are_classified():
    mutations = (
        "import importlib\nimportlib.import_module('libresbx.cli')\n",
        "loader = __import__\nloader('libresbx.cli', fromlist=('main',))\n",
        "from builtins import __import__ as load\nload('libresbx.cli')\n",
        "import libresbx as package\ngetattr(package, 'cli')\n",
        (
            "import libresbx as package\n"
            "from builtins import getattr as read\nread(package, 'cli')\n"
        ),
    )

    for source in mutations:
        assert internal_imports_from_source(source) == {"cli"}


def test_planned_and_observed_dependency_graphs_are_acyclic_and_separate():
    observed = {name: set() for name in PLANNED_MODULES}
    for module, path in source_modules().items():
        observed[module] = internal_imports(path)

    for graph_name, graph in (("planned", LEGAL_IMPORTS), ("observed", observed)):
        assert not _graph_violations(graph), (
            f"{graph_name} dependency violations: {_graph_violations(graph)}"
        )


def test_git_return_is_direct_to_host_refs_with_no_second_sync_object_database():
    git_return = (PACKAGE / "git_return.py").read_text()
    cli = (PACKAGE / "cli.py").read_text()
    git_return_tree = ast.parse(git_return)
    functions = {
        node.name
        for node in ast.walk(git_return_tree)
        if isinstance(node, ast.FunctionDef)
    }
    sync_limits = next(
        node
        for node in git_return_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "SyncLimits"
    )
    sync_limit_fields = {
        node.target.id
        for node in sync_limits.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    }
    transport_contract = ast.parse(
        (
            PACKAGE.parents[1] / "tests" / "contract" / "test_git_return_transport.py"
        ).read_text()
    )
    transport_definitions = {
        node.name
        for node in ast.walk(transport_contract)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef))
    }

    assert {
        "allocate_remote_tracking_prefix",
        "direct_sync_guest_heads",
        "synchronize_generation",
    } <= functions
    assert not {
        "_validate_private_tree",
        "_validate_generated_git_config",
    } & functions
    assert "ref_count" not in sync_limit_fields
    assert not {
        "_RaceBeforePush",
        "test_direct_fetch_reports_ref_set_larger_than_advertisement_limit",
    } & transport_definitions
    assert "refs/remotes" in git_return
    assert "--atomic" in git_return
    assert "--prune" in git_return
    assert "git_seed_mode" in git_return
    assert "sync.git" not in git_return
    assert "landings" not in git_return
    assert "session.synchronize_after_workload()" in cli
    assert "_coordinate_synchronization" in (
        PACKAGE / "microsandbox_backend.py"
    ).read_text()
    assert "provider_command in {\"exec\", \"sync\", \"stop\", \"rm\"}" in cli


def test_runtime_and_document_normalization_have_exact_alias_aware_owners():
    observed = set()
    for module, path in source_modules().items():
        observed.update(
            _normalization_sites(
                module,
                path.read_text(),
                _module_package(path, module),
            )
        )

    assert observed == NORMALIZATION_OWNERS, (
        f"normalization outside exact ownership: {observed - NORMALIZATION_OWNERS}; "
        f"missing owners: {NORMALIZATION_OWNERS - observed}"
    )


def test_cli_has_no_runtime_resource_or_backend_implementation_ownership():
    uses = _qualified_uses((PACKAGE / "cli.py").read_text())
    calls = {qualified for _scope, qualified, _node in uses.calls}
    prohibited = {
        "subprocess.run",
        "subprocess.Popen",
        "tempfile.mkdtemp",
        "shutil.copy2",
        "shutil.rmtree",
        "shutil.which",
        "os.path.realpath",
        "os.path.expanduser",
        "os.path.commonpath",
        "os.path.isdir",
        "os.path.isfile",
        "os.path.exists",
    }
    assert not calls & prohibited, f"CLI owns runtime machinery: {calls & prohibited}"


def test_sbx_compat_is_translation_only_and_owns_no_provider_runtime_or_state():
    path = PACKAGE / "sbx_compat.py"
    source = path.read_text()
    tree = ast.parse(source)
    imported_roots = {
        alias.name.split(".", 1)[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    imported_roots.update(
        node.module.split(".", 1)[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    )
    prohibited = {
        "docker",
        "json",
        "multiprocessing",
        "sqlite3",
        "subprocess",
        "threading",
    }

    assert internal_imports(path) == set()
    assert not imported_roots & prohibited
    assert "execute_provider" not in {
        node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
    }

    backend = PACKAGE / "microsandbox_backend.py"
    assert "sbx_compat" not in internal_imports(backend)
    cli_calls = {
        qualified
        for _scope, qualified, _node in _qualified_uses(
            (PACKAGE / "cli.py").read_text()
        ).calls
    }
    assert "libresbx.microsandbox_backend.execute_provider_command" in cli_calls


def test_compatibility_adds_no_docker_runtime_or_dependency_surface():
    root = PACKAGE.parents[1]
    project_metadata = (root / "pyproject.toml").read_text().casefold()
    prohibited_roots = {"docker", "docker_sbx", "containerd", "kata"}

    assert "docker" not in project_metadata
    assert not any(
        part.casefold().startswith(("docker", "kata"))
        for path in PACKAGE.rglob("*")
        for part in path.relative_to(PACKAGE).parts
    )

    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text())
        imported_roots = {
            alias.name.split(".", 1)[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        imported_roots.update(
            node.module.split(".", 1)[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        )
        assert not imported_roots & prohibited_roots, path


def test_normalization_classifier_resolves_import_and_assignment_aliases():
    imported_alias = "from os.path import realpath as canonicalize\ncanonicalize('x')\n"
    assigned_alias = "import os\ncanonicalize = os.path.realpath\ncanonicalize('x')\n"

    assert _normalization_sites("claude", imported_alias) == {
        ("claude", "<module>", "os.path.realpath")
    }
    assert _normalization_sites("claude", assigned_alias) == {
        ("claude", "<module>", "os.path.realpath")
    }


def test_finite_normalization_alias_and_reflection_forms_are_classified():
    mutations = {
        "import posixpath\nposixpath.realpath('x')\n": "os.path.realpath",
        "from pathlib import Path\nPath('x').absolute()\n": "pathlib.Path().absolute",
        "from pathlib import Path\nPath('x').expanduser()\n": "pathlib.Path().expanduser",
        (
            "import os\n"
            "from builtins import getattr as read\n"
            "canonicalize = read(os.path, 'realpath')\n"
            "canonicalize('x')\n"
        ): "os.path.realpath",
    }

    for source, canonical in mutations.items():
        assert ("claude", "<module>", canonical) in _normalization_sites(
            "claude", source
        )


def test_definition_time_normalization_is_visited_in_every_relevant_position():
    mutations = (
        "import os\ndef f(x=os.path.realpath('x')):\n    pass\n",
        "import os\ndef f(x: marker(os.path.realpath('x'))):\n    pass\n",
        "import os\n@marker(os.path.realpath('x'))\ndef f():\n    pass\n",
        "import os\nclass C(os.path.realpath('x')):\n    pass\n",
        "import os\n@marker(os.path.realpath('x'))\nclass C:\n    pass\n",
        "import os\nclass C(Base, key=os.path.realpath('x')):\n    pass\n",
    )

    for source in mutations:
        assert ("claude", "<module>", "os.path.realpath") in _normalization_sites(
            "claude", source
        )
