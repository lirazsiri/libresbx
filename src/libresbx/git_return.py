"""Git-aware KVM workspace policy and private host state.

This module owns the trust decision made before the Microsandbox adapter sees a
workspace.  It deliberately contains no Microsandbox subprocess handling and no
Git transport from a guest; those are separate lifecycle and synchronization
concerns.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable


SCHEMA_VERSION = 1
PRIVATE_GUEST_ROOT = "/workspace"
GENERATION_LABEL = "sbx.generation"
SESSION_LABEL = "sbx.git-session"


class GitWorkspaceError(ValueError):
    """A path is Git-shaped but cannot safely use private Git mode."""


class WorkspaceMode(Enum):
    PRIVATE_GIT = "private-git"
    LIVE_GIT = "live-git"
    LIVE_NON_GIT = "live-non-git"


class MaskKind(Enum):
    FILE = "file"
    DIRECTORY = "directory"


@dataclass(frozen=True)
class LiveMask:
    relative_path: str
    kind: MaskKind


LIVE_MASKS = (
    LiveMask(".mcp.json", MaskKind.FILE),
    LiveMask(".git/config", MaskKind.FILE),
    LiveMask(".git/config.worktree", MaskKind.FILE),
    LiveMask(".git/hooks", MaskKind.DIRECTORY),
    LiveMask(".codex", MaskKind.DIRECTORY),
    LiveMask(".claude", MaskKind.DIRECTORY),
    LiveMask(".cursor", MaskKind.DIRECTORY),
    LiveMask(".warp", MaskKind.DIRECTORY),
    LiveMask(".vscode", MaskKind.DIRECTORY),
)


@dataclass(frozen=True)
class SeedHead:
    name: str
    oid: str


@dataclass(frozen=True)
class GitRepository:
    root: str
    launch_relative_cwd: str
    git_dir: str
    common_dir: str
    object_dir: str
    object_format: str
    seed_heads: tuple[SeedHead, ...]
    head_oid: str | None

    @property
    def seed_roots(self) -> tuple[str, ...]:
        roots = list(dict.fromkeys(head.oid for head in self.seed_heads))
        if self.head_oid is not None and self.head_oid not in roots:
            roots.append(self.head_oid)
        return tuple(roots)


@dataclass(frozen=True)
class WorkspacePolicy:
    mode: WorkspaceMode
    source_root: str
    guest_root: str
    guest_cwd: str
    repository: GitRepository | None
    masks: tuple[LiveMask, ...]
    live_mask_error: str | None = None

    @property
    def private(self) -> bool:
        return self.mode is WorkspaceMode.PRIVATE_GIT

    @property
    def warning(self) -> str | None:
        if self.mode is WorkspaceMode.PRIVATE_GIT:
            return None
        reason = (
            "--live-workspace was requested"
            if self.mode is WorkspaceMode.LIVE_GIT
            else "the launch directory is not a Git worktree"
        )
        return (
            f"Warning: {reason}; the guest can modify host files directly. "
            "Known control-plane paths are masked, but live mode is not a "
            "security boundary."
        )


@dataclass(frozen=True)
class StateLayout:
    root: str

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> "StateLayout":
        xdg = environment.get("XDG_STATE_HOME")
        if xdg:
            if not os.path.isabs(xdg):
                raise GitWorkspaceError("XDG_STATE_HOME must be an absolute path")
            base = xdg
        else:
            home = environment.get("HOME")
            if not home or not os.path.isabs(home):
                raise GitWorkspaceError(
                    "HOME is required to locate private LibreSBX state"
                )
            base = os.path.join(home, ".local", "state")
        return cls(os.path.join(os.path.normpath(base), "libresbx"))

    @property
    def sandboxes(self) -> str:
        return os.path.join(self.root, "sandboxes")

    @property
    def landings(self) -> str:
        return os.path.join(self.root, "landings")

    @property
    def mask_directory(self) -> str:
        return os.path.join(self.root, "masks", "empty-directory")


@dataclass(frozen=True)
class GenerationManifest:
    sandbox_name: str
    identity: str
    generation: str
    session_id: str
    source_root: str
    guest_root: str
    relative_cwd: str
    object_format: str
    seed_heads: tuple[SeedHead, ...]
    seed_roots: tuple[str, ...]
    created_at: str
    landing_namespace: str
    landing_path: str
    schema_version: int = SCHEMA_VERSION

    def to_document(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "sandbox_name": self.sandbox_name,
            "identity": self.identity,
            "generation": self.generation,
            "session_id": self.session_id,
            "source_root": self.source_root,
            "guest_root": self.guest_root,
            "relative_cwd": self.relative_cwd,
            "object_format": self.object_format,
            "seed_heads": [
                {"name": head.name, "oid": head.oid} for head in self.seed_heads
            ],
            "seed_roots": list(self.seed_roots),
            "created_at": self.created_at,
            "landing_namespace": self.landing_namespace,
            "landing_path": self.landing_path,
        }


@dataclass(frozen=True)
class GenerationState:
    directory: str
    manifest_path: str
    seed_git_dir: str
    manifest: GenerationManifest

    @property
    def labels(self) -> tuple[tuple[str, str], ...]:
        return (
            (GENERATION_LABEL, self.manifest.generation),
            (SESSION_LABEL, self.manifest.session_id),
        )

    def validate_runtime_labels(self, labels: Mapping[str, object]) -> None:
        for name, expected in self.labels:
            if labels.get(name) != expected:
                raise GitWorkspaceError(
                    "Microsandbox generation labels do not match private host state"
                )


def load_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    dependencies: GitDependencies | None = None,
) -> GenerationState:
    """Load the sole active generation and validate its immutable binding."""

    identity_dir = os.path.join(layout.sandboxes, identity)
    _validate_state_directory_chain(layout, identity_dir)
    entries = [name for name in os.listdir(identity_dir) if not name.startswith(".")]
    if len(entries) != 1:
        raise GitWorkspaceError("private sandbox identity has no unique active generation")
    generation = entries[0]
    if not _valid_token(generation):
        raise GitWorkspaceError("private generation name is invalid")
    directory = os.path.join(identity_dir, generation)
    _validate_state_directory_chain(layout, directory)
    manifest_path = os.path.join(directory, "manifest.json")
    info = os.lstat(manifest_path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise GitWorkspaceError("private generation manifest has unsafe ownership or type")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise GitWorkspaceError("private generation manifest has unsafe mode")
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            document = json.load(stream)
    except (OSError, json.JSONDecodeError) as error:
        raise GitWorkspaceError("private generation manifest is unreadable") from error
    manifest = _manifest_from_document(document)
    if not _valid_token(manifest.generation) or not _valid_token(manifest.session_id):
        raise GitWorkspaceError("private generation manifest has invalid tokens")
    expected = {
        "sandbox_name": sandbox_name,
        "identity": identity,
        "generation": generation,
        "source_root": policy.source_root,
        "guest_root": policy.guest_root,
        "relative_cwd": (
            policy.repository.launch_relative_cwd if policy.repository else None
        ),
        "object_format": (
            policy.repository.object_format if policy.repository else None
        ),
    }
    actual = {
        "sandbox_name": manifest.sandbox_name,
        "identity": manifest.identity,
        "generation": manifest.generation,
        "source_root": manifest.source_root,
        "guest_root": manifest.guest_root,
        "relative_cwd": manifest.relative_cwd,
        "object_format": manifest.object_format,
    }
    if actual != expected:
        raise GitWorkspaceError("private generation manifest does not match this launch")
    if manifest.landing_namespace != f"refs/remotes/sbx-{manifest.session_id}":
        raise GitWorkspaceError("private generation manifest has an invalid namespace")
    if manifest.landing_path != os.path.join(
        layout.landings, manifest.session_id, "landing.git"
    ):
        raise GitWorkspaceError("private generation manifest has an invalid landing path")
    _validate_manifest_seeds(manifest)
    seed_git = os.path.join(directory, "seed.git")
    _validate_private_directory(seed_git)
    _validate_seed_snapshot(seed_git, manifest, dependencies)
    return GenerationState(directory, manifest_path, seed_git, manifest)


def discard_generation(state: GenerationState, layout: StateLayout) -> None:
    """Remove only a validated, unpublished active generation."""

    expected_parent = os.path.join(layout.sandboxes, state.manifest.identity)
    if os.path.dirname(state.directory) != expected_parent:
        raise GitWorkspaceError("refusing cleanup outside the private identity directory")
    _validate_state_directory_chain(layout, expected_parent)
    _validate_state_directory_chain(layout, state.directory)
    if os.path.basename(state.directory) != state.manifest.generation:
        raise GitWorkspaceError("refusing cleanup of a mismatched private generation")
    shutil.rmtree(state.directory)


def recover_stale_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    runtime_labels: Sequence[Mapping[str, object]],
    dependencies: GitDependencies | None = None,
) -> None:
    """Remove one stale active generation only when no matching VM exists."""

    identity_dir = os.path.join(layout.sandboxes, identity)
    _validate_state_directory_chain(layout, layout.sandboxes)
    try:
        os.lstat(identity_dir)
    except FileNotFoundError:
        return
    state = load_generation(
        layout,
        sandbox_name=sandbox_name,
        identity=identity,
        policy=policy,
        dependencies=dependencies,
    )
    if any(
        labels.get("sbx.identity") == identity
        or labels.get(GENERATION_LABEL) == state.manifest.generation
        or labels.get(SESSION_LABEL) == state.manifest.session_id
        for labels in runtime_labels
    ):
        raise GitWorkspaceError(
            "refusing stale-state recovery while a matching labeled sandbox exists"
        )
    discard_generation(state, layout)


@dataclass(frozen=True)
class GitDependencies:
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run


def validate_guest_repository_copy(
    repository: GitRepository,
    guest_root: str,
    execute: Callable[
        [Sequence[str], str], subprocess.CompletedProcess[str]
    ],
) -> None:
    """Probe a new guest copy before templates or workload execution."""

    def probe(
        arguments: Sequence[str], operation: str, allowed: tuple[int, ...] = (0,)
    ) -> subprocess.CompletedProcess[str]:
        result = execute(arguments, operation)
        if result.returncode not in allowed:
            detail = (result.stderr or result.stdout or "guest command failed").strip()
            raise GitWorkspaceError(f"{operation} failed: {detail}")
        return result

    object_format = probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "rev-parse",
            "--show-object-format=storage",
        ),
        "probe guest Git object format",
    ).stdout.strip()
    if object_format != repository.object_format:
        raise GitWorkspaceError(
            "guest Git object format does not match the immutable seed"
        )
    probe(
        ("/usr/bin/test", "-x", "/usr/bin/git-upload-pack"),
        "probe guest git-upload-pack",
    )
    advertised = probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "for-each-ref",
            "--format=%(refname)%00%(objectname)",
            "refs/heads",
        ),
        "compare private guest branches with seed",
    ).stdout
    actual_heads = _parse_seed_heads(advertised, 40 if object_format == "sha1" else 64)
    if actual_heads != repository.seed_heads:
        raise GitWorkspaceError("private guest branches do not match the immutable seed")
    resolved = probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "rev-parse",
            "--verify",
            "--quiet",
            "HEAD^{commit}",
        ),
        "compare private guest HEAD with seed",
        (0, 1),
    )
    actual_head = resolved.stdout.strip() or None
    if actual_head != repository.head_oid:
        raise GitWorkspaceError("private guest HEAD does not match the immutable seed")
    probe(
        (
            "/usr/bin/git",
            "-C",
            guest_root,
            "fsck",
            "--full",
            "--strict",
            "--no-dangling",
            "--no-reflogs",
        ),
        "validate private guest Git copy",
    )


def plan_workspace(
    cwd: str,
    *,
    live_workspace: bool = False,
    preview: bool = False,
    dependencies: GitDependencies | None = None,
) -> WorkspacePolicy:
    """Choose private Git or warned live mode for one launch directory."""

    canonical_cwd = os.path.realpath(cwd)
    if not os.path.isabs(canonical_cwd) or not os.path.isdir(canonical_cwd):
        raise GitWorkspaceError("working directory must be an existing directory")
    repository = discover_repository(canonical_cwd, dependencies=dependencies)
    if repository is None:
        mask_error = _live_mask_error(canonical_cwd, LIVE_MASKS)
        if mask_error and not preview:
            raise GitWorkspaceError(mask_error)
        return WorkspacePolicy(
            WorkspaceMode.LIVE_NON_GIT,
            canonical_cwd,
            canonical_cwd,
            canonical_cwd,
            None,
            LIVE_MASKS,
            mask_error,
        )
    if live_workspace:
        mask_error = _live_mask_error(repository.root, LIVE_MASKS)
        if mask_error and not preview:
            raise GitWorkspaceError(mask_error)
        return WorkspacePolicy(
            WorkspaceMode.LIVE_GIT,
            repository.root,
            repository.root,
            canonical_cwd,
            repository,
            LIVE_MASKS,
            mask_error,
        )
    guest_cwd = posix_join(PRIVATE_GUEST_ROOT, repository.launch_relative_cwd)
    return WorkspacePolicy(
        WorkspaceMode.PRIVATE_GIT,
        repository.root,
        PRIVATE_GUEST_ROOT,
        guest_cwd,
        repository,
        (),
        None,
    )


def discover_repository(
    cwd: str, *, dependencies: GitDependencies | None = None
) -> GitRepository | None:
    """Discover and validate a conventional, complete Git worktree.

    ``None`` is returned only when the path is definitively outside a Git
    worktree.  Git-shaped or ambiguous paths fail closed.
    """

    deps = dependencies or GitDependencies()
    root_result = _git(deps, cwd, ("rev-parse", "--show-toplevel"), check=False)
    if root_result.returncode != 0:
        bare_result = _git(
            deps, cwd, ("rev-parse", "--is-bare-repository"), check=False
        )
        if bare_result.returncode == 0 and bare_result.stdout.strip() == "true":
            raise GitWorkspaceError("bare Git repositories are unsupported launch roots")
        if _has_git_marker(cwd):
            raise GitWorkspaceError(
                "Git metadata is present but the repository could not be read; "
                "use --live-workspace only after reviewing the risk"
            )
        return None

    root = os.path.realpath(root_result.stdout.strip())
    launch = os.path.realpath(cwd)
    if not _within(launch, root):
        raise GitWorkspaceError("Git reported a worktree root outside the launch path")
    dot_git = os.path.join(root, ".git")
    _require_real_directory(dot_git, "repository .git directory")
    if _git_text(deps, root, ("rev-parse", "--is-bare-repository")) != "false":
        raise GitWorkspaceError("bare Git repositories are unsupported launch roots")

    git_dir = _resolved_git_path(deps, root, ("rev-parse", "--absolute-git-dir"))
    common_dir = _resolved_git_path(deps, root, ("rev-parse", "--git-common-dir"))
    object_dir = _resolved_git_path(deps, root, ("rev-parse", "--git-path", "objects"))
    for label, path in (
        ("Git directory", git_dir),
        ("Git common directory", common_dir),
        ("Git object directory", object_dir),
    ):
        if not _within(path, root):
            raise GitWorkspaceError(f"{label} is outside the copied repository root")
    if git_dir != os.path.realpath(dot_git):
        raise GitWorkspaceError("linked worktrees and external Git metadata are unsupported")

    shallow = _git_text(deps, root, ("rev-parse", "--is-shallow-repository"))
    if shallow != "false" or _nonempty(os.path.join(git_dir, "shallow")):
        raise GitWorkspaceError("shallow Git repositories are unsupported")
    for name in ("alternates", "http-alternates"):
        if _nonempty(os.path.join(object_dir, "info", name)):
            raise GitWorkspaceError("Git repositories with object alternates are unsupported")
    _reject_partial_clone(deps, root)

    object_format = _git_text(
        deps, root, ("rev-parse", "--show-object-format=storage")
    )
    if object_format not in {"sha1", "sha256"}:
        raise GitWorkspaceError(f"unsupported Git object format: {object_format!r}")
    oid_length = 40 if object_format == "sha1" else 64
    seed_heads = _read_seed_heads(deps, root, oid_length)
    head_oid = _read_head(deps, root, oid_length)

    index = _git(deps, root, ("ls-files", "--stage", "-z"))
    for entry in index.stdout.split("\0"):
        if entry.startswith("160000 "):
            raise GitWorkspaceError("submodules/gitlink index entries are unsupported")

    _git(
        deps,
        root,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
    )
    return GitRepository(
        root=root,
        launch_relative_cwd=os.path.relpath(launch, root),
        git_dir=git_dir,
        common_dir=common_dir,
        object_dir=object_dir,
        object_format=object_format,
        seed_heads=seed_heads,
        head_oid=head_oid,
    )


def initialize_state_layout(layout: StateLayout) -> None:
    """Create the private state roots and the directory-mask source."""

    _secure_parent_path(os.path.dirname(layout.root))
    for path in (
        layout.root,
        layout.sandboxes,
        layout.landings,
        os.path.dirname(layout.mask_directory),
        layout.mask_directory,
    ):
        _ensure_private_directory(path)


def create_generation(
    layout: StateLayout,
    *,
    sandbox_name: str,
    identity: str,
    policy: WorkspacePolicy,
    created_at: str,
    dependencies: GitDependencies | None = None,
) -> GenerationState:
    """Create one immutable private seed generation atomically.

    The caller must re-run repository discovery immediately before invoking this
    function.  A second discovery here detects source movement during seed
    materialization and removes the incomplete generation.
    """

    if not policy.private or policy.repository is None:
        raise GitWorkspaceError("generation state is only valid for private Git mode")
    initialize_state_layout(layout)
    if _paths_overlap(layout.root, policy.source_root):
        raise GitWorkspaceError("LibreSBX state must not overlap the source repository")
    identity_dir = os.path.join(layout.sandboxes, identity)
    _ensure_private_directory(identity_dir)
    if os.listdir(identity_dir):
        raise GitWorkspaceError(
            "private state already exists for this sandbox identity; reuse must "
            "validate its manifest and runtime labels"
        )

    generation = secrets.token_hex(16)
    session_id = secrets.token_hex(16)
    generation_dir = os.path.join(identity_dir, generation)
    os.mkdir(generation_dir, 0o700)
    os.mkdir(os.path.join(generation_dir, "locks"), 0o700)
    os.mkdir(os.path.join(generation_dir, "tmp"), 0o700)
    seed_git = os.path.join(generation_dir, "seed.git")
    landing_path = os.path.join(layout.landings, session_id, "landing.git")
    namespace = f"refs/remotes/sbx-{session_id}"
    manifest = GenerationManifest(
        sandbox_name=sandbox_name,
        identity=identity,
        generation=generation,
        session_id=session_id,
        source_root=policy.source_root,
        guest_root=policy.guest_root,
        relative_cwd=policy.repository.launch_relative_cwd,
        object_format=policy.repository.object_format,
        seed_heads=policy.repository.seed_heads,
        seed_roots=policy.repository.seed_roots,
        created_at=created_at,
        landing_namespace=namespace,
        landing_path=landing_path,
    )
    try:
        _materialize_seed(policy.repository, seed_git, dependencies)
        current = discover_repository(policy.source_root, dependencies=dependencies)
        if current is None or not _same_seed(policy.repository, current):
            raise GitWorkspaceError(
                "the source repository changed while its private seed was created; retry"
            )
        manifest_path = os.path.join(generation_dir, "manifest.json")
        _atomic_json(manifest_path, manifest.to_document())
        _fsync_directory(generation_dir)
    except BaseException:
        shutil.rmtree(generation_dir)
        raise
    return GenerationState(generation_dir, manifest_path, seed_git, manifest)


def private_identity_fragment(policy: WorkspacePolicy) -> dict[str, object]:
    """Return stable policy data for the backend's persistent identity.

    Seed OIDs are intentionally excluded: a persistent sandbox remains its
    creation snapshot when the host checkout advances.
    """

    return {
        "workspace_mode": policy.mode.value,
        "workspace_source_root": policy.source_root,
        "workspace_guest_root": policy.guest_root,
        "workspace_guest_cwd": policy.guest_cwd,
    }


def mask_source(layout: StateLayout, kind: MaskKind, empty_file: str) -> str:
    return empty_file if kind is MaskKind.FILE else layout.mask_directory


def posix_join(root: str, relative: str) -> str:
    if relative in {"", "."}:
        return root
    return root.rstrip("/") + "/" + relative.replace(os.sep, "/")


def _git(
    deps: GitDependencies,
    cwd: str,
    arguments: Sequence[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    environment = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/nonexistent"),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        completed = deps.run(
            ("git", "-C", cwd, *arguments),
            env=environment,
            check=False,
            capture_output=True,
            text=True,
        )
    except (OSError, ValueError) as error:
        raise GitWorkspaceError(f"could not inspect Git repository: {error}") from error
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "Git command failed").strip()
        raise GitWorkspaceError(detail)
    return completed


def _git_text(deps: GitDependencies, cwd: str, arguments: Sequence[str]) -> str:
    return _git(deps, cwd, arguments).stdout.strip()


def _resolved_git_path(
    deps: GitDependencies, cwd: str, arguments: Sequence[str]
) -> str:
    value = _git_text(deps, cwd, arguments)
    if not value:
        raise GitWorkspaceError("Git returned an empty metadata path")
    if not os.path.isabs(value):
        value = os.path.join(cwd, value)
    return os.path.realpath(value)


def _reject_partial_clone(deps: GitDependencies, root: str) -> None:
    for scope in ("--local", "--worktree"):
        result = _git(deps, root, ("config", scope, "--null", "--list"))
        for entry in result.stdout.split("\0"):
            if not entry:
                continue
            key = entry.split("\n", 1)[0].split("=", 1)[0].lower()
            if key == "extensions.partialclone" or (
                key.startswith("remote.")
                and key.endswith((".promisor", ".partialclonefilter"))
            ):
                raise GitWorkspaceError(
                    "partial/promisor Git repositories are unsupported"
                )


def _read_seed_heads(
    deps: GitDependencies, root: str, oid_length: int
) -> tuple[SeedHead, ...]:
    result = _git(
        deps,
        root,
        ("for-each-ref", "--format=%(refname)%00%(objectname)", "refs/heads"),
    )
    return _parse_seed_heads(result.stdout, oid_length)


def _parse_seed_heads(value: str, oid_length: int) -> tuple[SeedHead, ...]:
    heads = []
    for line in value.splitlines():
        try:
            name, oid = line.split("\0", 1)
        except ValueError as error:
            raise GitWorkspaceError("Git returned an invalid branch advertisement") from error
        if not name.startswith("refs/heads/") or not _valid_oid(oid, oid_length):
            raise GitWorkspaceError("Git returned an invalid branch ref or object ID")
        heads.append(SeedHead(name, oid))
    return tuple(heads)


def _read_head(deps: GitDependencies, root: str, oid_length: int) -> str | None:
    result = _git(
        deps, root, ("rev-parse", "--verify", "--quiet", "HEAD^{commit}"), check=False
    )
    if result.returncode == 1 and not result.stdout.strip():
        return None
    if result.returncode != 0:
        raise GitWorkspaceError("Git HEAD does not resolve to a commit")
    oid = result.stdout.strip()
    if not _valid_oid(oid, oid_length):
        raise GitWorkspaceError("Git returned an invalid HEAD object ID")
    return oid


def _materialize_seed(
    repository: GitRepository,
    destination: str,
    dependencies: GitDependencies | None,
) -> None:
    deps = dependencies or GitDependencies()
    empty_template = tempfile.mkdtemp(prefix="libresbx-git-template-")
    try:
        command = (
            "clone",
            "--bare",
            "--no-local",
            "--no-hardlinks",
            "--no-tags",
            f"--template={empty_template}",
            "--",
            repository.root,
            destination,
        )
        _git(deps, repository.root, command)
    finally:
        os.rmdir(empty_template)
    _git(deps, destination, ("config", "core.hooksPath", "/dev/null"))
    _git(deps, destination, ("config", "maintenance.auto", "false"))
    _git(deps, destination, ("config", "gc.auto", "0"))
    _git(deps, destination, ("config", "--remove-section", "remote.origin"), check=False)
    for head in repository.seed_heads:
        actual = _git_text(deps, destination, ("rev-parse", "--verify", head.name))
        if actual != head.oid:
            raise GitWorkspaceError("seed branch changed during snapshot creation")
    if repository.head_oid is not None:
        _git(
            deps,
            destination,
            ("update-ref", "refs/libresbx/seed-head", repository.head_oid),
        )
    _git(
        deps,
        destination,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
    )
    if _nonempty(os.path.join(destination, "objects", "info", "alternates")):
        raise GitWorkspaceError("seed snapshot unexpectedly uses object alternates")
    _harden_tree(destination)


def _same_seed(left: GitRepository, right: GitRepository) -> bool:
    return (
        left.root == right.root
        and left.object_format == right.object_format
        and left.seed_heads == right.seed_heads
        and left.head_oid == right.head_oid
    )


def _atomic_json(path: str, document: Mapping[str, object]) -> None:
    directory = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".manifest-", dir=directory)
    try:
        os.fchmod(descriptor, 0o600)
        payload = json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n"
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _ensure_private_directory(path: str) -> None:
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise GitWorkspaceError(f"private state path is not a real directory: {path}")
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise GitWorkspaceError(f"private state path has unsafe ownership or mode: {path}")


def _secure_parent_path(path: str) -> None:
    """Create a parent chain without traversing symlinks or writable owners."""

    if not os.path.isabs(path):
        raise GitWorkspaceError("private state parent must be absolute")
    current = os.path.sep
    for component in Path(path).parts[1:]:
        current = os.path.join(current, component)
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            os.mkdir(current, 0o700)
            info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise GitWorkspaceError(
                f"private state path component is not a real directory: {current}"
            )
        if info.st_uid not in {0, os.getuid()}:
            raise GitWorkspaceError(
                f"private state path component has an unexpected owner: {current}"
            )
        unsafe_write = stat.S_IMODE(info.st_mode) & 0o022
        sticky_root = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
        if unsafe_write and not sticky_root:
            raise GitWorkspaceError(
                f"private state path component is group/other writable: {current}"
            )


def _validate_state_directory_chain(layout: StateLayout, target: str) -> None:
    """Revalidate every lexical ancestor before reading or removing state."""

    root = os.path.normpath(layout.root)
    target = os.path.normpath(target)
    if not os.path.isabs(root) or not _within(target, root):
        raise GitWorkspaceError("private state target is outside its trusted root")

    current = os.path.sep
    root_parent = os.path.dirname(root)
    for component in Path(root_parent).parts[1:]:
        current = os.path.join(current, component)
        _validate_state_component(current, private=False)

    current = root_parent
    relative = os.path.relpath(target, root_parent)
    for component in Path(relative).parts:
        current = os.path.join(current, component)
        _validate_state_component(current, private=True)


def _validate_state_component(path: str, *, private: bool) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise GitWorkspaceError(f"private state path component is missing: {path}") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise GitWorkspaceError(
            f"private state path component is not a real directory: {path}"
        )
    if info.st_uid not in {0, os.getuid()}:
        raise GitWorkspaceError(
            f"private state path component has an unexpected owner: {path}"
        )
    mode = stat.S_IMODE(info.st_mode)
    if private:
        if info.st_uid != os.getuid() or mode & 0o077:
            raise GitWorkspaceError(
                f"private state path component has unsafe ownership or mode: {path}"
            )
    elif mode & 0o022 and not (
        info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
    ):
        raise GitWorkspaceError(
            f"private state path component is group/other writable: {path}"
        )


def _validate_private_directory(path: str) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise GitWorkspaceError(f"private state path is missing: {path}") from error
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise GitWorkspaceError(f"private state path is not a real directory: {path}")
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise GitWorkspaceError(f"private state path has unsafe ownership or mode: {path}")


def _manifest_from_document(document: object) -> GenerationManifest:
    if not isinstance(document, dict) or document.get("schema_version") != SCHEMA_VERSION:
        raise GitWorkspaceError("private generation manifest has an unsupported schema")
    required_strings = (
        "sandbox_name",
        "identity",
        "generation",
        "session_id",
        "source_root",
        "guest_root",
        "relative_cwd",
        "object_format",
        "created_at",
        "landing_namespace",
        "landing_path",
    )
    if any(not isinstance(document.get(name), str) for name in required_strings):
        raise GitWorkspaceError("private generation manifest has invalid fields")
    heads_value = document.get("seed_heads")
    roots_value = document.get("seed_roots")
    if not isinstance(heads_value, list) or not isinstance(roots_value, list):
        raise GitWorkspaceError("private generation manifest has invalid seed fields")
    heads = []
    for item in heads_value:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("oid"), str)
        ):
            raise GitWorkspaceError("private generation manifest has invalid seed heads")
        heads.append(SeedHead(item["name"], item["oid"]))
    if any(not isinstance(item, str) for item in roots_value):
        raise GitWorkspaceError("private generation manifest has invalid seed roots")
    return GenerationManifest(
        sandbox_name=document["sandbox_name"],
        identity=document["identity"],
        generation=document["generation"],
        session_id=document["session_id"],
        source_root=document["source_root"],
        guest_root=document["guest_root"],
        relative_cwd=document["relative_cwd"],
        object_format=document["object_format"],
        seed_heads=tuple(heads),
        seed_roots=tuple(roots_value),
        created_at=document["created_at"],
        landing_namespace=document["landing_namespace"],
        landing_path=document["landing_path"],
    )


def _validate_manifest_seeds(manifest: GenerationManifest) -> None:
    oid_length = 40 if manifest.object_format == "sha1" else 64
    if manifest.object_format not in {"sha1", "sha256"}:
        raise GitWorkspaceError("private generation manifest has invalid object format")
    if tuple(sorted(manifest.seed_heads, key=lambda head: head.name)) != manifest.seed_heads:
        raise GitWorkspaceError("private generation seed heads are not canonical")
    if len({head.name for head in manifest.seed_heads}) != len(manifest.seed_heads):
        raise GitWorkspaceError("private generation seed heads contain duplicates")
    for head in manifest.seed_heads:
        if not head.name.startswith("refs/heads/") or not _valid_oid(
            head.oid, oid_length
        ):
            raise GitWorkspaceError("private generation manifest has invalid seed refs")
    head_oids = list(dict.fromkeys(head.oid for head in manifest.seed_heads))
    if any(not _valid_oid(oid, oid_length) for oid in manifest.seed_roots):
        raise GitWorkspaceError("private generation manifest has invalid seed roots")
    if tuple(dict.fromkeys(manifest.seed_roots)) != manifest.seed_roots:
        raise GitWorkspaceError("private generation seed roots contain duplicates")
    if manifest.seed_roots[: len(head_oids)] != tuple(head_oids) or len(
        manifest.seed_roots
    ) > len(head_oids) + 1:
        raise GitWorkspaceError("private generation roots do not derive from seed heads")


def _validate_seed_snapshot(
    seed_git: str,
    manifest: GenerationManifest,
    dependencies: GitDependencies | None,
) -> None:
    deps = dependencies or GitDependencies()
    if _nonempty(os.path.join(seed_git, "objects", "info", "alternates")) or _nonempty(
        os.path.join(seed_git, "objects", "info", "http-alternates")
    ):
        raise GitWorkspaceError("private seed snapshot uses object alternates")
    actual_format = _git_text(
        deps, seed_git, ("rev-parse", "--show-object-format=storage")
    )
    if actual_format != manifest.object_format:
        raise GitWorkspaceError("private seed snapshot object format changed")
    oid_length = 40 if actual_format == "sha1" else 64
    actual_heads = _read_seed_heads(deps, seed_git, oid_length)
    if actual_heads != manifest.seed_heads:
        raise GitWorkspaceError("private seed snapshot branches do not match manifest")
    internal = _git(
        deps,
        seed_git,
        ("rev-parse", "--verify", "--quiet", "refs/libresbx/seed-head"),
        check=False,
    )
    internal_oid = internal.stdout.strip() if internal.returncode == 0 else None
    head_roots = [head.oid for head in manifest.seed_heads]
    expected_internal = next(
        (oid for oid in manifest.seed_roots if oid not in head_roots), None
    )
    # When HEAD equals a branch tip no extra ref is required, but create_generation
    # currently writes it; accept that exact seed root as well.
    if internal_oid is not None and internal_oid not in manifest.seed_roots:
        raise GitWorkspaceError("private seed snapshot HEAD root does not match manifest")
    if expected_internal is not None and internal_oid != expected_internal:
        raise GitWorkspaceError("private seed snapshot is missing detached HEAD root")
    _git(
        deps,
        seed_git,
        ("fsck", "--full", "--strict", "--no-dangling", "--no-reflogs"),
    )


def _valid_token(value: str) -> bool:
    return len(value) == 32 and all(character in "0123456789abcdef" for character in value)


def _require_real_directory(path: str, label: str) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError as error:
        raise GitWorkspaceError(f"{label} is missing") from error
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise GitWorkspaceError(f"{label} must be a real directory")


def _live_mask_error(root: str, masks: Sequence[LiveMask]) -> str | None:
    for mask in masks:
        current = root
        for component in Path(mask.relative_path).parts:
            current = os.path.join(current, component)
            try:
                info = os.lstat(current)
            except FileNotFoundError:
                return (
                    "installed Microsandbox cannot mask an absent live-workspace "
                    f"{mask.kind.value} without mutating the host: {current}"
                )
            if stat.S_ISLNK(info.st_mode):
                return f"live control-plane mask crosses a symlink: {current}"
        expected = stat.S_ISREG if mask.kind is MaskKind.FILE else stat.S_ISDIR
        if not expected(info.st_mode):
            return f"live control-plane mask has the wrong host type: {current}"
    return None


def _has_git_marker(cwd: str) -> bool:
    current = os.path.realpath(cwd)
    while True:
        try:
            marker = os.path.join(current, ".git")
            info = os.lstat(marker)
        except FileNotFoundError:
            pass
        else:
            # A direct marker is always relevant.  For ancestors, ignore stray
            # empty directories which Git itself does not recognize as a
            # repository (test/build roots sometimes contain one).
            if current == os.path.realpath(cwd) or not stat.S_ISDIR(info.st_mode):
                return True
            if os.path.exists(os.path.join(marker, "HEAD")) or os.path.exists(
                os.path.join(marker, "config")
            ):
                return True
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def _nonempty(path: str) -> bool:
    try:
        return os.path.getsize(path) > 0
    except FileNotFoundError:
        return False


def _valid_oid(value: str, length: int) -> bool:
    return len(value) == length and all(character in "0123456789abcdef" for character in value)


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _paths_overlap(left: str, right: str) -> bool:
    return _within(left, right) or _within(right, left)


def _fsync_directory(path: str) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _harden_tree(root: str) -> None:
    for current, directories, files in os.walk(root, followlinks=False):
        os.chmod(current, 0o700, follow_symlinks=False)
        for name in directories:
            path = os.path.join(current, name)
            if os.path.islink(path):
                raise GitWorkspaceError("private seed unexpectedly contains a symlink")
            os.chmod(path, 0o700, follow_symlinks=False)
        for name in files:
            path = os.path.join(current, name)
            if os.path.islink(path):
                raise GitWorkspaceError("private seed unexpectedly contains a symlink")
            os.chmod(path, 0o600, follow_symlinks=False)


def stable_workspace_key(policy: WorkspacePolicy) -> str:
    encoded = json.dumps(
        private_identity_fragment(policy), sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()
