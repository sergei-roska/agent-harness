from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agent_harness.core.drupal_rollout import review_drupal_rest_removals
from agent_harness.core.workspace_files import WorkspaceFilePolicy, WorkspaceFiles
from agent_harness.core.workspaces import (
    NO_CHANGE,
    GitCommandError,
    ProjectRepositorySettings,
    UnsafeRepositoryConfig,
    WorkspaceConflict,
    WorkspaceDirtyError,
    WorkspaceIntegrityError,
    WorkspaceInvalidInput,
    WorkspaceManager,
    WorkspaceNotFound,
    WorkspaceSettings,
    workspace_ref,
)
from agent_harness.providers.codex.adapter import CodexAdapterSettings
from agent_harness.providers.codex.launch import ScopeSettings

PATH = os.environ["PATH"]


def raw_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Plain git with a clean environment, used only to build and probe test repositories."""
    environment = {
        "PATH": PATH,
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
    return subprocess.run(
        ["git", "-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", *args],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        check=check,
    )


def write_script(path: Path, body: str) -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def base(tmp_path: Path) -> Path:
    root = tmp_path / "scratch"
    root.mkdir()
    return root.resolve()


@pytest.fixture
def repository(base: Path) -> Path:
    repo = base / "repo"
    repo.mkdir()
    raw_git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("hello\n")
    raw_git(repo, "add", "README.md")
    raw_git(repo, "commit", "-q", "-m", "initial")
    return repo


@pytest.fixture
def state_root(base: Path) -> Path:
    root = base / "state"
    root.mkdir()
    return root


def make_manager(
    state_root: Path,
    repository: Path,
    *,
    project_id: str = "proj",
    settings: WorkspaceSettings | None = None,
) -> WorkspaceManager:
    return WorkspaceManager(
        state_root,
        ProjectRepositorySettings(project_id, repository, "main"),
        settings if settings is not None else WorkspaceSettings(path=PATH),
    )


def make_product_manager(
    state_root: Path,
    repository: Path,
    *,
    project_id: str = "project.alpha",
) -> WorkspaceManager:
    return WorkspaceManager(
        state_root,
        ProjectRepositorySettings(project_id, repository, "main"),
        WorkspaceSettings(path=PATH),
        project_namespace=project_id,
    )


def make_separate_git_repository(root: Path) -> tuple[Path, Path]:
    repository = root / "separate-repository"
    git_dir = root / "separate-repository-metadata"
    repository.mkdir()
    raw_git(
        root,
        "init",
        "-q",
        "-b",
        "main",
        "--separate-git-dir",
        str(git_dir),
        str(repository),
    )
    (repository / "README.md").write_text("separate metadata\n")
    raw_git(repository, "add", "README.md")
    raw_git(repository, "commit", "-q", "-m", "initial")
    return repository, git_dir


@pytest.fixture
def manager(state_root: Path, repository: Path) -> WorkspaceManager:
    return make_manager(state_root, repository)


def head_of(path: Path, ref: str = "HEAD") -> str:
    return raw_git(path, "rev-parse", ref).stdout.strip()


# ---- create / resolve -------------------------------------------------------------------


def test_drupal_rollout_review_binds_deleted_plugin_and_config_to_commits(
    manager: WorkspaceManager, repository: Path
) -> None:
    plugin = repository / "module/src/Plugin/rest/resource/Test.php"
    unknown_plugin = repository / "module/src/Plugin/rest/resource/Unknown.php"
    config = repository / "config/rest.resource.test.yml"
    for path in (plugin, config):
        path.parent.mkdir(parents=True, exist_ok=True)
    plugin.write_text('/** @RestResource(\n * id = "sample"\n */\n')
    unknown_plugin.write_text("<?php // no recognised ID\n")
    config.write_text("plugin_id: sample\n")
    raw_git(repository, "add", ".")
    raw_git(repository, "commit", "-qm", "add rest resource")
    target = head_of(repository)
    manager.create("task.drupal")
    worktree = manager.resolve(workspace_ref("task.drupal"))
    (worktree / plugin.relative_to(repository)).unlink()
    (worktree / unknown_plugin.relative_to(repository)).unlink()
    (worktree / config.relative_to(repository)).unlink()
    manager.checkpoint("task.drupal", "remove rest resource")
    candidate = head_of(worktree)

    result = review_drupal_rest_removals(manager, "task.drupal", target, candidate)
    assert result.task_id == "task.drupal"
    assert (result.target_commit, result.candidate_commit, result.merge_base_commit) == (
        target,
        candidate,
        target,
    )
    assert result.requires_deployment_review
    assert len(result.deleted_plugins) == 2
    assert result.deleted_plugins[0].plugin_id == "sample"
    assert result.deleted_plugins[0].deleted_resource_configs == ("config/rest.resource.test.yml",)
    assert result.deleted_plugins[1].plugin_id is None
    assert result.deleted_plugins[1].deleted_resource_configs == ()
    assert not review_drupal_rest_removals(
        manager, "task.drupal", target, target
    ).requires_deployment_review


def test_deleted_commit_files_use_merge_base_and_exact_commits(
    manager: WorkspaceManager, repository: Path
) -> None:
    plugin = repository / "module" / "Plugin.php"
    plugin.parent.mkdir()
    plugin.write_bytes(b"original\n")
    raw_git(repository, "add", ".")
    raw_git(repository, "commit", "-qm", "add plugin")
    target = head_of(repository)
    manager.create("task.test")
    worktree = manager.resolve(workspace_ref("task.test"))
    (worktree / "module" / "Plugin.php").unlink()
    manager.checkpoint("task.test", "delete plugin")
    candidate = head_of(worktree)
    base, files = manager.read_deleted_commit_files(
        "task.test", target, candidate, lambda path: path.endswith(".php")
    )
    assert base == target
    assert files == (("module/Plugin.php", b"original\n"),)
    with pytest.raises(WorkspaceInvalidInput):
        manager.read_deleted_commit_files("task.test", "main", candidate, lambda path: True)


def test_create_makes_private_worktree_on_task_branch(
    manager: WorkspaceManager, repository: Path, state_root: Path
) -> None:
    record = manager.create("task-1")
    workspace = state_root / "workspaces" / "task-1"
    assert record.workspace_path == workspace
    assert stat.S_IMODE(workspace.stat().st_mode) == 0o700
    assert (workspace / "README.md").read_text() == "hello\n"
    assert record.branch == "harness/task-1"
    assert record.base_commit == head_of(repository, "main")
    assert head_of(repository, "harness/task-1") == record.base_commit
    assert (workspace / ".git").read_text() == f"gitdir: {record.git_dir}\n"
    assert record.git_dir.parent == repository / ".git" / "worktrees"
    assert stat.S_IMODE((state_root / "git-home").stat().st_mode) == 0o700
    assert list((state_root / "git-home").iterdir()) == []


def test_create_checks_out_private_tree_under_a_permissive_umask(
    state_root: Path, repository: Path
) -> None:
    # Live run: an owner started from a umask 002 shell got 0775 subdirectories, so the
    # Developer file policy refused every nested file.
    (repository / "docs").mkdir()
    (repository / "docs" / "plan.md").write_text("nested\n")
    raw_git(repository, "add", "docs/plan.md")
    raw_git(repository, "commit", "-q", "-m", "nested")
    previous = os.umask(0o002)
    try:
        record = make_manager(state_root, repository).create("task-umask")
    finally:
        os.umask(previous)
    nested = record.workspace_path / "docs"
    assert stat.S_IMODE(nested.stat().st_mode) & 0o022 == 0
    assert stat.S_IMODE((nested / "plan.md").stat().st_mode) & 0o022 == 0
    files = WorkspaceFiles(
        record.workspace_path,
        WorkspaceFilePolicy(read_prefixes=("docs",), write_prefixes=("docs",)),
    )
    assert files.read_bytes("docs/plan.md") == b"nested\n"


def test_product_namespace_isolates_same_task_across_projects_and_branch_refs(
    state_root: Path, repository: Path
) -> None:
    first = WorkspaceManager(
        state_root,
        ProjectRepositorySettings("project.alpha", repository, "main"),
        WorkspaceSettings(path=PATH),
        project_namespace="project.alpha",
    )
    second = WorkspaceManager(
        state_root,
        ProjectRepositorySettings("project.beta", repository, "main"),
        WorkspaceSettings(path=PATH),
        project_namespace="project.beta",
    )
    first_record = first.create("task.same")
    second_record = second.create("task.same")
    assert first_record.workspace_path != second_record.workspace_path
    assert first_record.project_id == "project.alpha"
    assert second_record.project_id == "project.beta"
    assert first_record.branch != second_record.branch
    assert first_record.branch == "harness/{}/{}".format(
        hashlib.sha256(b"project.alpha").hexdigest(), hashlib.sha256(b"task.same").hexdigest()
    )
    assert head_of(repository, first_record.branch) == first_record.base_commit
    assert head_of(repository, second_record.branch) == second_record.base_commit
    assert first_record.workspace_path.is_relative_to(
        state_root / "projects" / hashlib.sha256(b"project.alpha").hexdigest()
    )
    assert first.resolve(workspace_ref("task.same")) == first_record.workspace_path
    assert first.create("task.same") == first_record
    reopened = WorkspaceManager(
        state_root,
        ProjectRepositorySettings("project.alpha", repository, "main"),
        WorkspaceSettings(path=PATH),
        project_namespace="project.alpha",
    )
    assert reopened.create("task.same") == first_record
    assert reopened.resolve(workspace_ref("task.same")) == first_record.workspace_path


def test_product_namespace_must_match_project_and_defaults_keep_legacy_layout(
    state_root: Path, repository: Path
) -> None:
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceManager(
            state_root,
            ProjectRepositorySettings("project.alpha", repository, "main"),
            WorkspaceSettings(path=PATH),
            project_namespace="project.beta",
        )
    default = make_manager(state_root, repository)
    record = default.create("task.same")
    assert record.workspace_path == state_root / "workspaces" / "task.same"
    assert record.branch == "harness/task.same"
    assert (state_root / "workspace-records" / "task.same.json").is_file()
    assert (state_root / "git-home").is_dir()


def test_product_workspace_records_bind_all_four_directories(
    state_root: Path, repository: Path
) -> None:
    manager = make_product_manager(state_root, repository)
    record = manager.create("task.identity")
    paths = (
        ("workspace_identity", record.workspace_path),
        ("git_dir_identity", record.git_dir),
        ("repository_identity", record.repository_path),
        ("repository_git_dir_identity", record.repository_git_dir),
    )
    for field, path in paths:
        info = os.lstat(path)
        assert getattr(record, field) == (info.st_dev, info.st_ino)
    payload = json.loads(
        (
            state_root
            / "projects"
            / hashlib.sha256(b"project.alpha").hexdigest()
            / "workspace-records"
            / "task.identity.json"
        ).read_text()
    )
    for field, path in paths:
        info = os.lstat(path)
        assert payload[field] == {"device": info.st_dev, "inode": info.st_ino}
    before = json.dumps(payload, sort_keys=True).encode("ascii")
    assert manager.validate_binding("task.identity") == record
    after = json.dumps(
        json.loads(
            (
                state_root
                / "projects"
                / hashlib.sha256(b"project.alpha").hexdigest()
                / "workspace-records"
                / "task.identity.json"
            ).read_text()
        ),
        sort_keys=True,
    ).encode("ascii")
    assert after == before


def test_legacy_product_workspace_without_identity_fails_closed(
    state_root: Path, repository: Path
) -> None:
    manager = make_product_manager(state_root, repository)
    manager.create("task.legacy")
    path = (
        state_root
        / "projects"
        / hashlib.sha256(b"project.alpha").hexdigest()
        / "workspace-records"
        / "task.legacy.json"
    )
    payload = json.loads(path.read_text())
    for field in (
        "workspace_identity",
        "git_dir_identity",
        "repository_identity",
        "repository_git_dir_identity",
    ):
        payload.pop(field)
    path.write_text(json.dumps(payload, sort_keys=True))
    with pytest.raises(WorkspaceIntegrityError, match="unexpected record keys"):
        manager.validate_binding("task.legacy")


def test_non_product_workspace_record_bytes_keep_the_legacy_shape(
    manager: WorkspaceManager, state_root: Path, repository: Path
) -> None:
    record = manager.create("task.legacy-format")
    expected = json.dumps(
        {
            "schema_version": 1,
            "state": "ACTIVE",
            "task_id": record.task_id,
            "project_id": record.project_id,
            "repository_path": str(record.repository_path),
            "repository_git_dir": str(record.repository_git_dir),
            "git_dir": str(record.git_dir),
            "workspace_path": str(record.workspace_path),
            "branch": record.branch,
            "base_branch": record.base_branch,
            "base_commit": record.base_commit,
        },
        sort_keys=True,
    ).encode("ascii")
    assert (state_root / "workspace-records" / "task.legacy-format.json").read_bytes() == expected
    assert make_manager(state_root, repository).create("task.legacy-format") == record


@pytest.mark.parametrize("operation", ["validate", "resolve", "checkpoint", "inspect"])
def test_product_workspace_replacement_blocks_all_access_paths(
    state_root: Path, repository: Path, operation: str
) -> None:
    manager = make_product_manager(state_root, repository)
    record = manager.create("task.replaced")
    moved = record.workspace_path.with_name("workspace.original")
    record.workspace_path.rename(moved)
    record.workspace_path.mkdir(mode=0o700)
    with pytest.raises(WorkspaceIntegrityError):
        if operation == "validate":
            manager.validate_binding("task.replaced")
        elif operation == "resolve":
            manager.resolve(workspace_ref("task.replaced"))
        elif operation == "checkpoint":
            manager.checkpoint("task.replaced", "must not run git")
        else:
            manager.inspect("task.replaced")


@pytest.mark.parametrize("component", ["git_dir", "repository", "repository_git_dir", "gitfile"])
def test_product_workspace_metadata_replacements_are_refused_before_git(
    state_root: Path, repository: Path, component: str
) -> None:
    manager = make_product_manager(state_root, repository)
    record = manager.create("task.metadata")
    if component == "gitfile":
        (record.workspace_path / ".git").write_text(f"gitdir: {record.repository_git_dir}\n")
    else:
        path = {
            "git_dir": record.git_dir,
            "repository": record.repository_path,
            "repository_git_dir": record.repository_git_dir,
        }[component]
        backup = path.with_name(path.name + ".original")
        replacement = path.with_name(path.name + ".replacement")
        path.rename(backup)
        shutil.copytree(backup, replacement)
        replacement.rename(path)
    with pytest.raises(WorkspaceIntegrityError):
        manager.validate_binding("task.metadata")


def test_product_workspace_symlink_replacement_is_refused(
    state_root: Path, repository: Path
) -> None:
    manager = make_product_manager(state_root, repository)
    record = manager.create("task.symlink")
    moved = record.workspace_path.with_name("workspace.original")
    record.workspace_path.rename(moved)
    record.workspace_path.symlink_to(moved, target_is_directory=True)
    with pytest.raises(WorkspaceIntegrityError):
        manager.validate_binding("task.symlink")


@pytest.mark.parametrize("change", ["retarget", "remove", "symlink"])
def test_product_source_git_locator_changes_are_refused(
    state_root: Path, base: Path, change: str
) -> None:
    repository, git_dir = make_separate_git_repository(base)
    manager = make_product_manager(state_root, repository)
    record = manager.create("task.source-locator")
    locator = repository / ".git"
    assert record.repository_git_dir == git_dir

    if change == "retarget":
        other_git_dir = base / "other-git-metadata"
        raw_git(base, "init", "-q", "--bare", str(other_git_dir))
        locator.write_text(f"gitdir: {other_git_dir}\n")
    elif change == "remove":
        locator.unlink()
    else:
        original = base / "original-source-gitfile"
        locator.rename(original)
        locator.symlink_to(original)

    with pytest.raises(WorkspaceIntegrityError):
        manager.validate_binding("task.source-locator")


def test_product_bare_source_repository_without_git_locator_remains_supported(
    state_root: Path, base: Path, repository: Path
) -> None:
    bare_repository = base / "bare-repository"
    raw_git(base, "clone", "-q", "--bare", str(repository), str(bare_repository))
    manager = make_product_manager(state_root, bare_repository)
    record = manager.create("task.bare-source")

    assert record.repository_git_dir == bare_repository
    assert not (bare_repository / ".git").exists()
    assert manager.validate_binding("task.bare-source") == record


def test_create_is_idempotent_and_survives_restart(
    manager: WorkspaceManager, state_root: Path, repository: Path
) -> None:
    first = manager.create("task-1")
    assert manager.create("task-1") == first
    assert make_manager(state_root, repository).create("task-1") == first


def test_create_refuses_existing_directory_branch_and_other_project(
    manager: WorkspaceManager, state_root: Path, repository: Path
) -> None:
    (state_root / "workspaces" / "task-dir").mkdir()
    with pytest.raises(WorkspaceConflict):
        manager.create("task-dir")
    raw_git(repository, "branch", "harness/task-br")
    with pytest.raises(WorkspaceConflict):
        manager.create("task-br")
    assert not (state_root / "workspaces" / "task-br").exists()
    manager.create("task-1")
    other = make_manager(state_root, repository, project_id="other")
    with pytest.raises(WorkspaceConflict):
        other.create("task-1")


@pytest.mark.parametrize("task_id", ["", "Task", "a/b", "a..b", "../x", "x.lock", "a" * 65, "-x"])
def test_invalid_task_ids_are_refused(manager: WorkspaceManager, task_id: str) -> None:
    with pytest.raises(WorkspaceInvalidInput):
        manager.create(task_id)


def test_missing_base_branch_is_refused_without_side_effects(
    state_root: Path, repository: Path
) -> None:
    manager = WorkspaceManager(
        state_root,
        ProjectRepositorySettings("proj", repository, "nope"),
        WorkspaceSettings(path=PATH),
    )
    with pytest.raises(WorkspaceInvalidInput):
        manager.create("task-1")
    assert not (state_root / "workspaces" / "task-1").exists()


def test_linked_worktree_cannot_be_the_repository(
    manager: WorkspaceManager, state_root: Path, repository: Path
) -> None:
    record = manager.create("task-1")
    nested = make_manager(state_root, record.workspace_path)
    with pytest.raises(WorkspaceInvalidInput):
        nested.create("task-2")


def test_resolve_returns_absolute_path_and_fits_the_adapter_resolver(
    manager: WorkspaceManager, state_root: Path
) -> None:
    record = manager.create("task-1")
    reference = workspace_ref("task-1")
    assert manager.resolve(reference) == record.workspace_path
    adapter = CodexAdapterSettings(
        codex_binary=Path("/bin/true"),
        profiles_root=state_root / "profiles",
        path=PATH,
        workspace_resolver=manager.resolve,
        scope=ScopeSettings(),
    )
    resolved = adapter.workspace_resolver(reference)
    assert resolved.is_absolute() and resolved.is_dir() and ".." not in resolved.parts
    with pytest.raises(WorkspaceInvalidInput):
        manager.resolve("project-workspace")
    with pytest.raises(WorkspaceNotFound):
        manager.resolve(workspace_ref("task-9"))


# ---- checkpoint / inspect / remove ------------------------------------------------------


def test_checkpoint_commits_changes_and_reports_no_change(
    manager: WorkspaceManager, repository: Path
) -> None:
    record = manager.create("task-1")
    assert manager.checkpoint("task-1", "nothing yet") == NO_CHANGE
    (record.workspace_path / "new.txt").write_text("data\n")
    commit = manager.checkpoint("task-1", "attempt 1")
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert head_of(repository, "harness/task-1") == commit
    assert head_of(repository, "main") == record.base_commit
    author = raw_git(repository, "log", "-1", "--format=%an <%ae>|%s", commit).stdout.strip()
    assert author == "Agent Harness <harness@localhost>|attempt 1"
    assert manager.checkpoint("task-1", "again") == NO_CHANGE


def test_checkpoint_never_stages_ignored_files(manager: WorkspaceManager, repository: Path) -> None:
    record = manager.create("task-1")
    workspace = record.workspace_path
    (workspace / ".gitignore").write_text("secret.env\nbuild/\n")
    (workspace / "secret.env").write_text("token\n")
    (workspace / "build").mkdir()
    (workspace / "build" / "out.bin").write_text("x\n")
    (workspace / "kept.txt").write_text("k\n")
    commit = manager.checkpoint("task-1", "ignored stay out")
    files = raw_git(repository, "ls-tree", "-r", "--name-only", commit).stdout.split()
    assert sorted(files) == [".gitignore", "README.md", "kept.txt"]


def test_checkpoint_rejects_bad_messages(manager: WorkspaceManager) -> None:
    manager.create("task-1")
    for message in ("", "   ", "a\x00b", "x" * 5000):
        with pytest.raises(WorkspaceInvalidInput):
            manager.checkpoint("task-1", message)


def test_inspect_reports_status_commits_and_diff_stat(manager: WorkspaceManager) -> None:
    record = manager.create("task-1")
    (record.workspace_path / "a.txt").write_text("a\n")
    manager.checkpoint("task-1", "first")
    (record.workspace_path / "README.md").write_text("changed\n")
    (record.workspace_path / "untracked.txt").write_text("u\n")
    report = manager.inspect("task-1")
    assert report.branch == "harness/task-1"
    assert report.base_commit == record.base_commit
    assert " M README.md" in report.status and "?? untracked.txt" in report.status
    assert report.commits.splitlines() == [f"{report.head_commit} first"]
    assert "a.txt" in report.diff_stat and "README.md" in report.diff_stat
    assert "a.txt" in report.diff and "hello" in report.diff and "changed" in report.diff
    assert not (
        report.status_truncated
        or report.commits_truncated
        or report.diff_stat_truncated
        or report.diff_truncated
    )


def test_inspect_output_is_bounded(state_root: Path, repository: Path) -> None:
    manager = make_manager(
        state_root, repository, settings=WorkspaceSettings(path=PATH, inspect_max_bytes=256)
    )
    record = manager.create("task-1")
    (record.workspace_path / "README.md").write_text("x" * 2000)
    for index in range(200):
        (record.workspace_path / f"file-{index:04d}.txt").write_text("x\n")
    report = manager.inspect("task-1")
    assert report.status_truncated
    assert len(report.status.encode()) <= 256
    assert report.diff_truncated
    assert len(report.diff.encode()) <= 256


def test_remove_requires_clean_worktree_and_keeps_branch(
    manager: WorkspaceManager, repository: Path, state_root: Path
) -> None:
    record = manager.create("task-1")
    (record.workspace_path / "dirty.txt").write_text("d\n")
    with pytest.raises(WorkspaceDirtyError):
        manager.remove("task-1")
    assert record.workspace_path.is_dir()
    commit = manager.checkpoint("task-1", "work")
    manager.remove("task-1")
    assert not record.workspace_path.exists()
    assert not record.git_dir.exists()
    assert head_of(repository, "harness/task-1") == commit
    manager.remove("task-1")
    with pytest.raises(WorkspaceNotFound):
        manager.resolve(workspace_ref("task-1"))
    with pytest.raises(WorkspaceConflict):
        manager.create("task-1")
    assert raw_git(repository, "worktree", "list").stdout.count("\n") == 1


def test_remove_refuses_modified_tracked_file(manager: WorkspaceManager) -> None:
    record = manager.create("task-1")
    (record.workspace_path / "README.md").write_text("edited\n")
    with pytest.raises(WorkspaceDirtyError):
        manager.remove("task-1")


def test_remove_of_unknown_task_is_not_found(manager: WorkspaceManager) -> None:
    with pytest.raises(WorkspaceNotFound):
        manager.remove("task-9")


# ---- hardening: environment, argv, hooks, drivers ---------------------------------------


def test_ambient_git_environment_and_user_config_are_ignored(
    state_root: Path, repository: Path, base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = base / "ambient-marker"
    program = write_script(base / "ambient.sh", f"cat; echo ran >> {marker}")
    home = base / "ambient-home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        f'[filter "x"]\n\tclean = {program}\n[core]\n\thooksPath = {base}/hooks\n'
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.setenv("GIT_DIR", "/nonexistent")
    monkeypatch.setenv("GIT_WORK_TREE", "/nonexistent")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Ambient")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "ambient@example.invalid")
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", str(program))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "filter.y.clean")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(program))
    monkeypatch.setenv("GIT_SSH_COMMAND", str(program))
    manager = make_manager(state_root, repository)
    record = manager.create("task-1")
    (record.workspace_path / ".gitattributes").write_text("* filter=x\n")
    (record.workspace_path / "f.txt").write_text("f\n")
    commit = manager.checkpoint("task-1", "ambient")
    manager.inspect("task-1")
    assert not marker.exists()
    author = raw_git(repository, "log", "-1", "--format=%an <%ae>", commit).stdout.strip()
    assert author == "Agent Harness <harness@localhost>"


def test_every_git_command_is_hardened(
    manager: WorkspaceManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded: list[tuple[list[str], dict[str, str], bool]] = []
    real_popen = subprocess.Popen

    def spy(command: Sequence[str], *args: Any, **kwargs: Any) -> Any:
        recorded.append((list(command), dict(kwargs["env"]), bool(kwargs.get("shell"))))
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    record = manager.create("task-1")
    (record.workspace_path / "a.txt").write_text("a\n")
    manager.checkpoint("task-1", "m")
    manager.inspect("task-1")
    manager.resolve(workspace_ref("task-1"))
    manager.remove("task-1")
    assert len(recorded) >= 15
    seen_verbs: set[str] = set()
    for command, environment, shell in recorded:
        assert shell is False
        assert Path(command[0]).is_absolute()
        assert set(environment) == {
            "PATH",
            "HOME",
            "XDG_CONFIG_HOME",
            "GIT_CONFIG_NOSYSTEM",
            "GIT_CONFIG_GLOBAL",
            "GIT_TERMINAL_PROMPT",
            "GIT_PAGER",
            "GIT_OPTIONAL_LOCKS",
            "LANG",
        }
        assert environment["GIT_CONFIG_NOSYSTEM"] == "1"
        assert environment["GIT_CONFIG_GLOBAL"] == "/dev/null"
        assert environment["GIT_TERMINAL_PROMPT"] == "0"
        assert environment["GIT_PAGER"] == "cat"
        assert environment["HOME"].endswith("/git-home")
        joined = " ".join(command)
        for needed in (
            "core.hooksPath=/dev/null",
            "core.fsmonitor=false",
            "user.name=Agent Harness",
            "user.email=harness@localhost",
            "commit.gpgsign=false",
            "gc.auto=0",
        ):
            assert needed in joined
        verb = next(
            part
            for part in command[1:]
            if not part.startswith("-")
            and "=" not in part
            and part not in {record.git_dir.as_posix(), record.workspace_path.as_posix()}
            and not part.startswith("/")
            and part != command[0]
        )
        seen_verbs.add(verb)
        if verb == "diff":
            assert "--no-ext-diff" in command or "--cached" in command
            assert "--no-textconv" in command
        if verb == "add":
            assert command[command.index("add") + 1 :] == ["-A"]
        if "--work-tree" in command:
            assert command[command.index("--git-dir") + 1] == str(record.git_dir)
            assert command[command.index("--work-tree") + 1] == str(record.workspace_path)
        elif verb in {"status", "log", "commit", "add"}:
            raise AssertionError(f"workspace command without --work-tree: {command}")
    assert {"add", "commit", "status", "log", "diff", "worktree", "config"} <= seen_verbs


def test_hooks_do_not_run(state_root: Path, repository: Path, base: Path) -> None:
    marker = base / "hook-marker"
    for name in (
        "pre-commit",
        "post-commit",
        "post-checkout",
        "commit-msg",
        "reference-transaction",
    ):
        write_script(repository / ".git" / "hooks" / name, f"echo {name} >> {marker}")
    manager = make_manager(state_root, repository)
    record = manager.create("task-1")
    (record.workspace_path / "a.txt").write_text("a\n")
    manager.checkpoint("task-1", "hooks")
    manager.inspect("task-1")
    manager.remove("task-1")
    assert not marker.exists()
    # Control: the same hooks do run under plain git, so the marker mechanism is meaningful.
    (repository / "b.txt").write_text("b\n")
    raw_git(repository, "add", "b.txt")
    raw_git(repository, "commit", "-q", "-m", "control")
    assert marker.exists()


def test_repository_config_programs_are_neutralized(
    state_root: Path, repository: Path, base: Path
) -> None:
    marker = base / "program-marker"
    program = write_script(base / "program.sh", f"echo ran >> {marker}\nexit 0")
    hooks = base / "other-hooks"
    hooks.mkdir()
    write_script(hooks / "pre-commit", f"echo hook >> {marker}")
    for key, value in (
        ("core.fsmonitor", str(program)),
        ("core.hooksPath", str(hooks)),
        ("commit.gpgsign", "true"),
        ("gpg.program", str(program)),
        ("core.editor", str(program)),
        ("core.pager", str(program)),
        ("core.sshCommand", str(program)),
        ("diff.external", str(program)),
        ("diff.color.command", "true"),
    ):
        raw_git(repository, "config", key, value)
    raw_git(repository, "config", "--unset", "diff.color.command")
    manager = make_manager(state_root, repository)
    record = manager.create("task-1")
    (record.workspace_path / "a.txt").write_text("a\n")
    (record.workspace_path / "README.md").write_text("changed\n")
    manager.checkpoint("task-1", "neutralized")
    (record.workspace_path / "README.md").write_text("changed again\n")
    report = manager.inspect("task-1")
    assert "README.md" in report.diff_stat
    assert not marker.exists()


@pytest.mark.parametrize(
    "key",
    [
        "filter.x.clean",
        "filter.x.smudge",
        "filter.x.process",
        "filter.x.required",
        "filter.x.y.clean",
        "diff.x.command",
        "diff.x.textconv",
        "merge.x.driver",
        "Filter.X.clean",
    ],
)
def test_repository_with_driver_config_is_refused_at_create(
    state_root: Path, repository: Path, base: Path, key: str
) -> None:
    marker = base / "driver-marker"
    program = write_script(base / "driver.sh", f"cat; echo ran >> {marker}")
    raw_git(repository, "config", key, str(program) if not key.endswith("required") else "true")
    manager = make_manager(state_root, repository)
    with pytest.raises(UnsafeRepositoryConfig):
        manager.create("task-1")
    assert not (state_root / "workspaces" / "task-1").exists()
    assert not (state_root / "workspace-records" / "task-1.json").exists()
    assert raw_git(repository, "branch", "--list", "harness/task-1").stdout.strip() == ""
    assert not marker.exists()


def test_driver_in_included_config_is_refused(
    state_root: Path, repository: Path, base: Path
) -> None:
    extra = base / "extra.gitconfig"
    extra.write_text('[filter "x"]\n\tclean = cat\n')
    raw_git(repository, "config", "include.path", str(extra))
    with pytest.raises(UnsafeRepositoryConfig):
        make_manager(state_root, repository).create("task-1")


def test_unrelated_diff_and_merge_settings_are_allowed(state_root: Path, repository: Path) -> None:
    raw_git(repository, "config", "diff.x.binary", "true")
    raw_git(repository, "config", "diff.x.xfuncname", "^foo")
    raw_git(repository, "config", "merge.x.name", "label")
    raw_git(repository, "config", "diff.algorithm", "patience")
    make_manager(state_root, repository).create("task-1")


def test_workspace_gitattributes_cannot_select_a_driver_added_later(
    state_root: Path, repository: Path, base: Path
) -> None:
    marker = base / "late-driver-marker"
    program = write_script(base / "late.sh", f"cat; echo ran >> {marker}")
    manager = make_manager(state_root, repository)
    record = manager.create("task-1")
    workspace = record.workspace_path
    (workspace / ".gitattributes").write_text("* filter=x\n*.txt diff=x\n")
    (workspace / "a.txt").write_text("a\n")
    raw_git(repository, "config", "filter.x.clean", str(program))
    raw_git(repository, "config", "diff.x.textconv", str(program))
    for operation in (
        lambda: manager.checkpoint("task-1", "m"),
        lambda: manager.inspect("task-1"),
        lambda: manager.resolve(workspace_ref("task-1")),
        lambda: manager.remove("task-1"),
    ):
        with pytest.raises(UnsafeRepositoryConfig):
            operation()
    assert not marker.exists()
    assert raw_git(repository, "rev-parse", "harness/task-1").stdout.strip() == record.base_commit
    # Control: plain git in the same worktree does run the driver, so the check is what protects.
    raw_git(
        workspace,
        "--git-dir",
        str(record.git_dir),
        "--work-tree",
        str(workspace),
        "add",
        "-A",
    )
    assert marker.exists()


def test_workspace_gitattributes_alone_is_harmless_without_driver_config(
    manager: WorkspaceManager, base: Path
) -> None:
    marker = base / "none-marker"
    record = manager.create("task-1")
    (record.workspace_path / ".gitattributes").write_text("* filter=x merge=x diff=x\n")
    (record.workspace_path / "a.txt").write_text("a\n")
    commit = manager.checkpoint("task-1", "m")
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert not marker.exists()


def test_nested_repository_configuration_is_not_executed(
    manager: WorkspaceManager, base: Path
) -> None:
    marker = base / "nested-marker"
    program = write_script(base / "nested.sh", f"echo ran >> {marker}\nexit 0")
    record = manager.create("task-1")
    nested = record.workspace_path / "vendor" / "lib"
    nested.mkdir(parents=True)
    raw_git(nested, "init", "-q", "-b", "main")
    (nested / "x.txt").write_text("x\n")
    raw_git(nested, "add", "x.txt")
    raw_git(nested, "commit", "-q", "-m", "inner")
    with (nested / ".git" / "config").open("a") as handle:
        handle.write(f"[core]\n\tfsmonitor = {program}\n\thooksPath = {base}\n")
        handle.write(f'[filter "x"]\n\tclean = {program}\n')
    write_script(nested / ".git" / "hooks" / "pre-commit", f"echo ran >> {marker}")
    manager.checkpoint("task-1", "embedded repository")
    (nested / "x.txt").write_text("changed\n")
    manager.checkpoint("task-1", "embedded repository changed")
    manager.inspect("task-1")
    with pytest.raises(WorkspaceDirtyError):
        manager.remove("task-1")
    assert not marker.exists()
    # Control: plain git over the same worktree does start the nested repository's program.
    raw_git(
        record.workspace_path,
        "--git-dir",
        str(record.git_dir),
        "--work-tree",
        str(record.workspace_path),
        "status",
        "--short",
    )
    assert marker.exists()


# ---- hardening: workspace .git file -----------------------------------------------------


def evil_gitdir(base: Path) -> tuple[Path, Path]:
    marker = base / "evil-marker"
    program = write_script(base / "evil.sh", f"cat; echo ran >> {marker}")
    evil = base / "evil"
    evil.mkdir()
    raw_git(evil, "init", "-q", "-b", "main")
    with (evil / ".git" / "config").open("a") as handle:
        handle.write(f'[core]\n\tfsmonitor = {program}\n[filter "x"]\n\tclean = {program}\n')
    return evil / ".git", marker


def all_operations(manager: WorkspaceManager) -> list[Any]:
    return [
        lambda: manager.checkpoint("task-1", "m"),
        lambda: manager.inspect("task-1"),
        lambda: manager.resolve(workspace_ref("task-1")),
        lambda: manager.remove("task-1"),
        lambda: manager.create("task-1"),
    ]


def test_rewritten_git_file_is_detected_and_never_followed(
    manager: WorkspaceManager, base: Path
) -> None:
    record = manager.create("task-1")
    evil_dir, marker = evil_gitdir(base)
    (record.workspace_path / ".git").write_text(f"gitdir: {evil_dir}\n")
    (record.workspace_path / ".gitattributes").write_text("* filter=x\n")
    for operation in all_operations(manager):
        with pytest.raises(WorkspaceIntegrityError):
            operation()
    assert not marker.exists()
    assert not (record.workspace_path / "evil").exists()


@pytest.mark.parametrize(
    "content",
    [
        "gitdir: ../../../elsewhere\n",
        "gitdir: /tmp\n",
        "garbage\n",
        "",
        "gitdir: RECORDED\nextra: line\n",
        "gitdir: RECORDED/\n",
        "gitdir:  RECORDED\n",
    ],
)
def test_malformed_or_altered_git_file_variants_are_detected(
    manager: WorkspaceManager, content: str
) -> None:
    record = manager.create("task-1")
    (record.workspace_path / ".git").write_text(content.replace("RECORDED", str(record.git_dir)))
    with pytest.raises(WorkspaceIntegrityError):
        manager.checkpoint("task-1", "m")


def test_git_file_replaced_by_symlink_directory_or_removed_is_detected(
    manager: WorkspaceManager, base: Path
) -> None:
    record = manager.create("task-1")
    gitfile = record.workspace_path / ".git"
    original = gitfile.read_bytes()
    gitfile.unlink()
    with pytest.raises(WorkspaceIntegrityError):
        manager.inspect("task-1")
    other = base / "other-gitfile"
    other.write_bytes(original)
    gitfile.symlink_to(other)
    with pytest.raises(WorkspaceIntegrityError):
        manager.inspect("task-1")
    gitfile.unlink()
    gitfile.mkdir()
    with pytest.raises(WorkspaceIntegrityError):
        manager.inspect("task-1")
    gitfile.rmdir()
    gitfile.write_bytes(original)
    assert manager.inspect("task-1").branch == "harness/task-1"


def test_workspace_replaced_by_symlink_is_detected(manager: WorkspaceManager, base: Path) -> None:
    record = manager.create("task-1")
    moved = base / "moved"
    record.workspace_path.rename(moved)
    record.workspace_path.symlink_to(moved)
    with pytest.raises(WorkspaceIntegrityError):
        manager.inspect("task-1")


def test_tampered_record_is_detected(manager: WorkspaceManager, state_root: Path) -> None:
    manager.create("task-1")
    path = state_root / "workspace-records" / "task-1.json"
    text = path.read_text()
    path.write_text(text.replace("workspaces/task-1", "workspaces/task-2"))
    with pytest.raises(WorkspaceIntegrityError):
        manager.inspect("task-1")
    path.write_text("{}")
    with pytest.raises(WorkspaceIntegrityError):
        manager.inspect("task-1")


# ---- command failures -------------------------------------------------------------------


def test_command_timeout_is_a_typed_error_and_kills_the_group(
    state_root: Path, repository: Path, base: Path
) -> None:
    bin_dir = base / "bin"
    bin_dir.mkdir()
    marker = base / "slow-marker"
    write_script(bin_dir / "git", f"PATH={PATH}\nsleep 30 &\necho $! > {marker}\nwait")
    manager = WorkspaceManager(
        state_root,
        ProjectRepositorySettings("proj", repository, "main"),
        WorkspaceSettings(path=str(bin_dir), command_timeout_seconds=0.5),
    )
    with pytest.raises(GitCommandError):
        manager.create("task-1")
    child = int(marker.read_text().strip())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    raise AssertionError("background child of the timed-out git command is still alive")


# ---- settings ---------------------------------------------------------------------------


def test_settings_validation(state_root: Path, repository: Path, tmp_path: Path) -> None:
    with pytest.raises(WorkspaceInvalidInput):
        ProjectRepositorySettings("Proj", repository, "main")
    with pytest.raises(WorkspaceInvalidInput):
        ProjectRepositorySettings("proj", Path("relative"), "main")
    with pytest.raises(WorkspaceInvalidInput):
        ProjectRepositorySettings("proj", repository, "-bad")
    with pytest.raises(WorkspaceInvalidInput):
        ProjectRepositorySettings("proj", repository, "a..b")
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceSettings(path="")
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceSettings(path=PATH, identity_name="a\nb")
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceSettings(path=PATH, command_timeout_seconds=0)
    project = ProjectRepositorySettings("proj", repository, "main")
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceManager(Path("relative"), project, WorkspaceSettings(path=PATH))
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceManager(state_root / "missing", project, WorkspaceSettings(path=PATH))
    with pytest.raises(WorkspaceInvalidInput):
        WorkspaceManager(state_root, project, WorkspaceSettings(path="/nonexistent-bin"))


def test_existing_only_project_directories_are_never_created_or_repaired(
    state_root: Path, repository: Path
) -> None:
    project = ProjectRepositorySettings("proj", repository, "main")
    settings = WorkspaceSettings(path=PATH)
    project_root = state_root / "projects" / hashlib.sha256(b"proj").hexdigest()
    with pytest.raises(WorkspaceInvalidInput, match="required Harness workspace directory"):
        WorkspaceManager(
            state_root,
            project,
            settings,
            project_namespace="proj",
            existing_only_directories=True,
        )
    assert not (state_root / "projects").exists()

    required = (
        state_root / "projects",
        project_root,
        project_root / "workspaces",
        project_root / "workspace-records",
        project_root / "git-home",
    )
    for directory in required:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    WorkspaceManager(
        state_root,
        project,
        settings,
        project_namespace="proj",
        existing_only_directories=True,
    )

    git_home = project_root / "git-home"
    git_home.rmdir()
    with pytest.raises(WorkspaceInvalidInput, match="required Harness workspace directory"):
        WorkspaceManager(
            state_root,
            project,
            settings,
            project_namespace="proj",
            existing_only_directories=True,
        )
    assert not git_home.exists()


# ---- create rollback, relative paths ----------------------------------------------------


def test_relative_worktree_paths_setting_of_the_repository_is_overridden(
    state_root: Path, repository: Path
) -> None:
    raw_git(repository, "config", "worktree.useRelativePaths", "true")
    record = make_manager(state_root, repository).create("task-1")
    assert (record.workspace_path / ".git").read_text() == f"gitdir: {record.git_dir}\n"


def _worktree_debris(repository: Path, state_root: Path, task_id: str) -> list[str]:
    found = []
    if (state_root / "workspaces" / task_id).exists():
        found.append("directory")
    if raw_git(repository, "branch", "--list", f"harness/{task_id}").stdout.strip():
        found.append("branch")
    admin = repository / ".git" / "worktrees"
    if admin.exists() and any(admin.iterdir()):
        found.append("metadata")
    if (state_root / "workspace-records" / f"{task_id}.json").exists():
        found.append("record")
    return found


@pytest.mark.parametrize("stage", ["worktree-add", "after-add-gitfile", "record-write"])
def test_failed_create_rolls_back_what_it_made_and_can_be_retried(
    manager: WorkspaceManager,
    state_root: Path,
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    if stage == "worktree-add":
        real_text = manager._git_text

        def failing_text(*args: Any, **kwargs: Any) -> str:
            if args[1][0] == "worktree":
                real_text(*args, **kwargs)
                raise GitCommandError("injected failure after worktree add")
            return real_text(*args, **kwargs)

        monkeypatch.setattr(manager, "_git_text", failing_text)
    elif stage == "after-add-gitfile":

        def failing_gitfile(workspace: Path) -> Path:
            raise WorkspaceIntegrityError("injected gitfile failure")

        monkeypatch.setattr(manager, "_read_gitfile", failing_gitfile)
    else:

        def failing_write(*args: Any, **kwargs: Any) -> None:
            raise OSError("injected record write failure")

        monkeypatch.setattr(manager, "_write_record", failing_write)
    with pytest.raises((GitCommandError, WorkspaceIntegrityError, OSError)):
        manager.create("task-1")
    assert _worktree_debris(repository, state_root, "task-1") == []
    monkeypatch.undo()
    record = manager.create("task-1")
    assert record.branch == "harness/task-1"


def test_rollback_leaves_unrelated_worktrees_branches_and_stale_entries_alone(
    manager: WorkspaceManager,
    state_root: Path,
    repository: Path,
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = base / "user-worktree"
    raw_git(repository, "worktree", "add", "-q", "-b", "user-branch", str(other))
    stale = base / "stale-worktree"
    raw_git(repository, "worktree", "add", "-q", "-b", "stale-branch", str(stale))
    shutil.rmtree(stale)
    monkeypatch.setattr(
        manager, "_write_record", lambda *a, **k: (_ for _ in ()).throw(OSError("injected"))
    )
    with pytest.raises(OSError):
        manager.create("task-1")
    monkeypatch.undo()
    assert other.is_dir()
    listing = raw_git(repository, "worktree", "list", "--porcelain").stdout
    assert str(other) in listing and str(stale) in listing
    assert "harness/task-1" not in raw_git(repository, "branch", "--list").stdout
    assert "user-branch" in raw_git(repository, "branch", "--list").stdout
    assert "stale-branch" in raw_git(repository, "branch", "--list").stdout


def test_conflicting_create_does_not_touch_the_existing_directory_or_branch(
    manager: WorkspaceManager, state_root: Path, repository: Path
) -> None:
    existing = state_root / "workspaces" / "task-dir"
    existing.mkdir()
    (existing / "keep.txt").write_text("keep\n")
    with pytest.raises(WorkspaceConflict):
        manager.create("task-dir")
    assert (existing / "keep.txt").read_text() == "keep\n"
    raw_git(repository, "branch", "harness/task-br")
    with pytest.raises(WorkspaceConflict):
        manager.create("task-br")
    assert raw_git(repository, "branch", "--list", "harness/task-br").stdout.strip()


# ---- remove: what is deleted ------------------------------------------------------------


def test_remove_deletes_ignored_files_and_leaves_symlink_targets_alone(
    manager: WorkspaceManager, base: Path, repository: Path
) -> None:
    record = manager.create("task-1")
    workspace = record.workspace_path
    outside = base / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("precious\n")
    (workspace / ".gitignore").write_text("build/\nsecret.env\nlink\n")
    (workspace / "build").mkdir()
    (workspace / "build" / "out.bin").write_text("x\n")
    (workspace / "secret.env").write_text("token\n")
    (workspace / "link").symlink_to(outside)
    manager.checkpoint("task-1", "work")
    manager.remove("task-1")
    assert not workspace.exists()
    assert (outside / "precious.txt").read_text() == "precious\n"
    assert raw_git(repository, "branch", "--list", "harness/task-1").stdout.strip()


@pytest.mark.parametrize("kind", ["ignored-directory", "ignored-gitfile", "hidden-under-tracked"])
def test_remove_refuses_nested_repositories_even_when_ignored(
    manager: WorkspaceManager, base: Path, kind: str
) -> None:
    record = manager.create("task-1")
    workspace = record.workspace_path
    if kind == "ignored-directory":
        (workspace / ".gitignore").write_text("nested/\n")
        manager.checkpoint("task-1", "ignore")
        (workspace / "nested").mkdir()
        raw_git(workspace / "nested", "init", "-q", "-b", "main")
        (workspace / "nested" / "work.txt").write_text("unpushed work\n")
        raw_git(workspace / "nested", "add", "work.txt")
        raw_git(workspace / "nested", "commit", "-q", "-m", "inner")
        survivor = workspace / "nested" / "work.txt"
    elif kind == "ignored-gitfile":
        (workspace / ".gitignore").write_text("cache/\n")
        manager.checkpoint("task-1", "ignore")
        (workspace / "cache" / "deep").mkdir(parents=True)
        (workspace / "cache" / "deep" / ".git").write_text(f"gitdir: {base}/elsewhere\n")
        survivor = workspace / "cache" / "deep" / ".git"
    else:
        (workspace / "src").mkdir()
        (workspace / "src" / "a.txt").write_text("a\n")
        manager.checkpoint("task-1", "tracked")
        raw_git(workspace / "src", "init", "-q", "-b", "main")
        survivor = workspace / "src" / ".git"
    assert manager.inspect("task-1").status.strip() == ""
    with pytest.raises(WorkspaceDirtyError, match="nested repository"):
        manager.remove("task-1")
    assert survivor.exists()


# ---- agent-written .gitmodules ----------------------------------------------------------


def test_gitmodules_update_command_fails_the_checkpoint_without_running_anything(
    manager: WorkspaceManager, base: Path
) -> None:
    marker = base / "submodule-marker"
    record = manager.create("task-1")
    workspace = record.workspace_path
    (workspace / ".gitmodules").write_text(
        f'[submodule "n1"]\n\tpath = n1\n\turl = ./n1\n\tupdate = !echo ran >> {marker}\n'
    )
    (workspace / "n1").mkdir()
    raw_git(workspace / "n1", "init", "-q", "-b", "main")
    (workspace / "n1" / "x.txt").write_text("x\n")
    raw_git(workspace / "n1", "add", "x.txt")
    raw_git(workspace / "n1", "commit", "-q", "-m", "inner")
    with pytest.raises(GitCommandError):
        manager.checkpoint("task-1", "submodule update command")
    assert not marker.exists()
