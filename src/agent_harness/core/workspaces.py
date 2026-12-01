"""Task workspaces on git worktrees, driven through a hardened git invocation (M2 D4).

The workspace directory is inside the provider sandbox's writable root, so everything in it is
untrusted: the `.git` file, `.gitattributes`, nested repositories and file contents. The user's
repository (outside the sandbox) is trusted only as far as its configuration is checked here.
Every git command therefore runs with an explicit minimal environment, the recorded worktree git
directory instead of the workspace `.git` file, and neutralized hooks, filesystem monitors and
external programs. A repository whose configuration defines a content filter, a diff or textconv
command or a merge driver is refused, because a workspace `.gitattributes` could select it.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

WORKSPACE_REF_PREFIX: Final = "task-workspace:"
NO_CHANGE: Final = "no change"

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$")
_BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
_IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@+-]*$")
_COMMIT_ID = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_MAX_ID_LENGTH = 64
_MAX_FILESYSTEM_IDENTITY = 2**64 - 1
_MAX_MESSAGE_BYTES = 4096
_MAX_GITFILE_BYTES = 4096
_MAX_RECORD_BYTES = 65536
_MAX_SCAN_ENTRIES = 1_000_000
_DEFAULT_CAPTURE_BYTES = 1_048_576
_ERROR_TEXT_BYTES = 300
_RECORD_KEYS = frozenset(
    {
        "schema_version",
        "state",
        "task_id",
        "project_id",
        "repository_path",
        "repository_git_dir",
        "git_dir",
        "workspace_path",
        "branch",
        "base_branch",
        "base_commit",
    }
)
_PRODUCT_IDENTITY_KEYS = frozenset(
    {
        "workspace_identity",
        "git_dir_identity",
        "repository_identity",
        "repository_git_dir_identity",
    }
)


class WorkspaceError(Exception):
    """Base class for workspace failures."""


class WorkspaceInvalidInput(WorkspaceError):
    """An argument or setting is malformed."""


class WorkspaceConflict(WorkspaceError):
    """The target branch, directory or record already exists and is not the same workspace."""


class WorkspaceNotFound(WorkspaceError):
    """No active recorded workspace exists for the Task."""


class WorkspaceIntegrityError(WorkspaceError):
    """The workspace no longer matches what the Harness recorded; the Task must not continue."""


class UnsafeRepositoryConfig(WorkspaceError):
    """The repository configuration defines a filter, diff command or merge driver."""


class WorkspaceDirtyError(WorkspaceError):
    """The worktree has uncommitted changes and cannot be removed."""


class GitCommandError(WorkspaceError):
    """A hardened git command failed or timed out."""


def workspace_ref(task_id: str) -> str:
    """Return the opaque workspace reference for a Task."""
    _require_id(task_id, "task_id")
    return f"{WORKSPACE_REF_PREFIX}{task_id}"


def _require_id(value: object, label: str) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= _MAX_ID_LENGTH
        or _ID_PATTERN.fullmatch(value) is None
        or value.endswith(".lock")
    ):
        raise WorkspaceInvalidInput(f"{label} is not a valid opaque identifier")
    return value


def _require_branch_name(value: object) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 200
        or _BRANCH_PATTERN.fullmatch(value) is None
        or ".." in value
        or "//" in value
        or "/." in value
        or value.endswith(("/", ".", ".lock"))
        or "@{" in value
    ):
        raise WorkspaceInvalidInput("base_branch is not a safe branch name")
    return value


@dataclass(frozen=True)
class ProjectRepositorySettings:
    """Project repository configuration: a local repository and the branch Tasks start from."""

    project_id: str
    repository_path: Path
    base_branch: str

    def __post_init__(self) -> None:
        _require_id(self.project_id, "project_id")
        if (
            not isinstance(self.repository_path, Path)
            or not self.repository_path.is_absolute()
            or ".." in self.repository_path.parts
            or "\x00" in str(self.repository_path)
        ):
            raise WorkspaceInvalidInput("repository_path must be an absolute Path without '..'")
        _require_branch_name(self.base_branch)


@dataclass(frozen=True)
class WorkspaceRecord:
    """What the Harness recorded when it created a workspace."""

    task_id: str
    project_id: str
    repository_path: Path
    repository_git_dir: Path
    git_dir: Path
    workspace_path: Path
    branch: str
    base_branch: str
    base_commit: str
    workspace_identity: tuple[int, int] | None = None
    git_dir_identity: tuple[int, int] | None = None
    repository_identity: tuple[int, int] | None = None
    repository_git_dir_identity: tuple[int, int] | None = None
    state: str = "ACTIVE"


@dataclass(frozen=True)
class WorkspaceInspection:
    """Bounded view of a workspace, including its diff against the base."""

    task_id: str
    branch: str
    base_commit: str
    head_commit: str
    status: str
    commits: str
    diff_stat: str
    diff: str
    status_truncated: bool
    commits_truncated: bool
    diff_stat_truncated: bool
    diff_truncated: bool


@dataclass(frozen=True)
class WorkspaceSettings:
    """Immutable manager inputs. Nothing is read from the environment."""

    path: str
    identity_name: str = "Agent Harness"
    identity_email: str = "harness@localhost"
    command_timeout_seconds: float = 120.0
    inspect_max_bytes: int = 32768

    def __post_init__(self) -> None:
        if not isinstance(self.path, str) or not self.path or "\x00" in self.path:
            raise WorkspaceInvalidInput("path must be a non-empty string")
        for value in (self.identity_name, self.identity_email):
            if not isinstance(value, str) or _IDENTITY_PATTERN.fullmatch(value) is None:
                raise WorkspaceInvalidInput("commit identity must be plain ASCII text")
        if self.command_timeout_seconds <= 0:
            raise WorkspaceInvalidInput("command_timeout_seconds must be positive")
        if not 256 <= self.inspect_max_bytes <= 1_048_576:
            raise WorkspaceInvalidInput("inspect_max_bytes is out of range")


@dataclass(frozen=True)
class _Result:
    returncode: int
    stdout: bytes
    stdout_truncated: bool
    stderr: bytes


class _Capture(threading.Thread):
    """Reads a pipe to the end, keeping at most `cap` bytes."""

    def __init__(self, stream: Any, cap: int) -> None:
        super().__init__(daemon=True)
        self._stream = stream
        self._cap = cap
        self.data = bytearray()
        self.truncated = False

    def run(self) -> None:
        try:
            while True:
                chunk = self._stream.read(65536)
                if not chunk:
                    return
                room = self._cap - len(self.data)
                if room > 0:
                    self.data += chunk[:room]
                if len(chunk) > max(room, 0):
                    self.truncated = True
        except (OSError, ValueError):
            return


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _printable(data: bytes) -> str:
    text = data[:_ERROR_TEXT_BYTES].decode("utf-8", "replace")
    return text.encode("ascii", "backslashreplace").decode("ascii").replace("\n", " ").strip()


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "replace").encode("ascii", "backslashreplace").decode("ascii")


def _config_key_is_unsafe(key: str) -> bool:
    parts = key.split(".")
    section = parts[0].lower()
    variable = parts[-1].lower()
    if section == "filter":
        return True
    if section == "diff" and len(parts) >= 3 and variable in {"command", "textconv"}:
        return True
    return section == "merge" and len(parts) >= 3 and variable == "driver"


class WorkspaceManager:
    """Creates, inspects, checkpoints and removes the git worktree of each Task."""

    def __init__(
        self,
        state_root: Path,
        project: ProjectRepositorySettings,
        settings: WorkspaceSettings,
        *,
        project_namespace: str | None = None,
        existing_only_directories: bool = False,
    ) -> None:
        if not isinstance(state_root, Path) or not state_root.is_absolute():
            raise WorkspaceInvalidInput("state_root must be an absolute Path")
        if ".." in state_root.parts or state_root != state_root.resolve():
            raise WorkspaceInvalidInput("state_root must be a canonical path")
        if not state_root.is_dir():
            raise WorkspaceInvalidInput("state_root must be an existing directory")
        if not isinstance(project, ProjectRepositorySettings):
            raise WorkspaceInvalidInput("project must be ProjectRepositorySettings")
        if not isinstance(settings, WorkspaceSettings):
            raise WorkspaceInvalidInput("settings must be WorkspaceSettings")
        if type(existing_only_directories) is not bool:
            raise WorkspaceInvalidInput("existing_only_directories must be a bool")
        if project_namespace is not None:
            _require_id(project_namespace, "project_namespace")
            if project_namespace != project.project_id:
                raise WorkspaceInvalidInput("project_namespace must match project.project_id")
        git = shutil.which("git", path=settings.path)
        if git is None or not Path(git).is_absolute():
            raise WorkspaceInvalidInput("git was not found on the configured PATH")
        self._git_binary = git
        self._root = state_root
        self._project = project
        self._settings = settings
        self._project_namespace = project_namespace
        self._existing_only_directories = existing_only_directories
        if project_namespace is None:
            workspace_root = state_root
        else:
            project_hash = hashlib.sha256(project_namespace.encode("utf-8")).hexdigest()
            projects_root = state_root / "projects"
            self._ensure_directory(projects_root)
            workspace_root = projects_root / project_hash
            self._ensure_directory(workspace_root)
        self._workspaces = workspace_root / "workspaces"
        self._records = workspace_root / "workspace-records"
        self._home = workspace_root / "git-home"
        for directory in (self._workspaces, self._records, self._home):
            self._ensure_directory(directory)
        self._lock_path = self._records / ".lock"
        self._env = {
            "PATH": settings.path,
            "HOME": str(self._home),
            "XDG_CONFIG_HOME": str(self._home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "cat",
            "GIT_OPTIONAL_LOCKS": "0",
            "LANG": "C",
        }

    def _ensure_directory(self, path: Path) -> None:
        if self._existing_only_directories:
            _require_existing_private_dir(path)
        else:
            _ensure_private_dir(path)

    # ---- public API ---------------------------------------------------------------------

    def create(self, task_id: str) -> WorkspaceRecord:
        """Create the Task worktree, or return the same recorded workspace if it exists."""
        _require_id(task_id, "task_id")
        with self._locked():
            existing = self._load_record(task_id)
            if existing is not None:
                if existing.state != "ACTIVE":
                    raise WorkspaceConflict("the workspace of this Task was removed")
                self._require_same_project(existing)
                self._verify(existing)
                return existing
            workspace = self._workspaces / task_id
            branch = self._branch_name(task_id)
            if os.path.lexists(workspace):
                raise WorkspaceConflict("workspace directory exists without a record")
            repository_identity = (
                _directory_identity(self._project.repository_path)
                if self._project_namespace is not None
                else None
            )
            repository_git_dir = self._repository_git_dir()
            repository_git_dir_identity = None
            if self._project_namespace is not None:
                repository_git_dir_identity = _directory_identity(repository_git_dir)
            self._check_config(repository_git_dir)
            if self._git_ok(
                ["--git-dir", str(repository_git_dir)],
                ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            ):
                raise WorkspaceConflict("branch exists without a record")
            base_ref = f"refs/heads/{self._project.base_branch}"
            resolved = self._git(
                ["--git-dir", str(repository_git_dir)],
                ["rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"],
            )
            base_commit = resolved.stdout.decode("ascii", "replace").strip()
            if resolved.returncode != 0 or _COMMIT_ID.fullmatch(base_commit) is None:
                raise WorkspaceInvalidInput("base branch does not name a commit")
            os.mkdir(workspace, 0o700)
            try:
                os.chmod(workspace, 0o700)
                self._git_text(
                    ["--git-dir", str(repository_git_dir)],
                    ["worktree", "add", "--no-track", "-b", branch, str(workspace), base_ref],
                    cwd=self._home,
                )
                git_dir = self._read_gitfile(workspace)
                worktrees = repository_git_dir / "worktrees"
                if git_dir.parent != worktrees or not git_dir.is_dir():
                    raise WorkspaceIntegrityError(
                        "git created an unexpected worktree git directory"
                    )
                workspace_identity = None
                git_dir_identity = None
                if self._project_namespace is not None:
                    workspace_identity = _directory_identity(workspace)
                    git_dir_identity = _directory_identity(git_dir)
                    if (
                        _directory_identity(self._project.repository_path) != repository_identity
                        or _directory_identity(repository_git_dir) != repository_git_dir_identity
                    ):
                        raise WorkspaceIntegrityError(
                            "source repository identity changed while creating the workspace"
                        )
                record = WorkspaceRecord(
                    task_id=task_id,
                    project_id=self._project.project_id,
                    repository_path=self._project.repository_path,
                    repository_git_dir=repository_git_dir,
                    git_dir=git_dir,
                    workspace_path=workspace,
                    branch=branch,
                    base_branch=self._project.base_branch,
                    base_commit=base_commit,
                    workspace_identity=workspace_identity,
                    git_dir_identity=git_dir_identity,
                    repository_identity=repository_identity,
                    repository_git_dir_identity=repository_git_dir_identity,
                )
                self._write_record(record)
            except BaseException:
                self._roll_back_create(repository_git_dir, workspace, branch, base_commit)
                raise
            return record

    def _roll_back_create(
        self, repository_git_dir: Path, workspace: Path, branch: str, base_commit: str
    ) -> None:
        """Undo a failed create. Runs only for state this create made: it first verified that
        neither the directory nor the branch existed, and holds the manager lock. Best effort;
        the original error is what the caller sees."""
        try:
            worktrees = repository_git_dir / "worktrees"
            backlink = f"{workspace}/.git"
            if worktrees.is_dir() and not worktrees.is_symlink():
                for entry in worktrees.iterdir():
                    try:
                        if (
                            entry.is_dir()
                            and not entry.is_symlink()
                            and (entry / "gitdir").read_text().strip() == backlink
                        ):
                            shutil.rmtree(entry)
                    except OSError:
                        continue
            if os.path.lexists(workspace) and not workspace.is_symlink():
                shutil.rmtree(workspace)
            tip = self._git(
                ["--git-dir", str(repository_git_dir)],
                ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
            )
            if tip.returncode == 0 and tip.stdout.decode("ascii", "replace").strip() == base_commit:
                self._git(
                    ["--git-dir", str(repository_git_dir)],
                    ["update-ref", "-d", f"refs/heads/{branch}"],
                )
        except (OSError, WorkspaceError):
            pass

    def resolve(self, workspace_ref_value: str) -> Path:
        """Resolve a workspace reference to the absolute workspace path.

        Usable as the Codex adapter `workspace_resolver`. The recorded `.git` file and the
        repository configuration are verified on every call.
        """
        if not isinstance(workspace_ref_value, str) or not workspace_ref_value.startswith(
            WORKSPACE_REF_PREFIX
        ):
            raise WorkspaceInvalidInput("not a task workspace reference")
        task_id = workspace_ref_value[len(WORKSPACE_REF_PREFIX) :]
        return self._active(task_id).workspace_path

    def validate_binding(self, task_id: str) -> WorkspaceRecord:
        """Read and validate a Product workspace binding without mutating it."""
        if self._project_namespace is None:
            raise WorkspaceInvalidInput("workspace binding validation requires a Product Project")
        with self._locked():
            return self._active(task_id)

    def read_deleted_commit_files(
        self,
        task_id: str,
        target_commit: str,
        candidate_commit: str,
        select: Callable[[str], bool],
    ) -> tuple[str, tuple[tuple[str, bytes], ...]]:
        """Read selected deleted files from the merge base of two exact commits.

        This is a bounded committed-object read, not a working tree inspection or validation
        verdict. The caller supplies a selection function and decides how to interpret the bytes.
        """
        if any(
            not isinstance(commit, str) or _COMMIT_ID.fullmatch(commit) is None
            for commit in (target_commit, candidate_commit)
        ) or not callable(select):
            raise WorkspaceInvalidInput("commit IDs and file selector are invalid")
        with self._locked():
            record = self._active(task_id)
            location = self._base(record)
            base = self._git_text(location, ["merge-base", target_commit, candidate_commit]).strip()
            if _COMMIT_ID.fullmatch(base) is None:
                raise GitCommandError("git did not return a merge base commit")
            result = self._git(
                location,
                [
                    "diff",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-renames",
                    "--diff-filter=D",
                    "--name-only",
                    "-z",
                    base,
                    candidate_commit,
                    "--",
                ],
                cap=_DEFAULT_CAPTURE_BYTES,
            )
            if result.returncode or result.stdout_truncated:
                raise GitCommandError("deleted file list is unavailable or too large")
            if result.stdout and not result.stdout.endswith(b"\0"):
                raise GitCommandError("deleted file list is malformed")
            paths = [os.fsdecode(path) for path in result.stdout.split(b"\0") if path]
            selected = [path for path in paths if select(path)]
            if len(selected) > 100:
                raise GitCommandError("too many deleted files selected")
            files: list[tuple[str, bytes]] = []
            total = 0
            for path in selected:
                blob = self._git(location, ["cat-file", "blob", f"{base}:{path}"], cap=1_048_576)
                total += len(blob.stdout)
                if blob.returncode or blob.stdout_truncated or total > 4_194_304:
                    raise GitCommandError("deleted file content is unavailable or too large")
                files.append((path, blob.stdout))
            self._active(task_id)
            return base, tuple(files)

    @property
    def has_product_identity_bindings(self) -> bool:
        """Whether records use the Product-only physical identity contract."""
        return self._project_namespace is not None

    def checkpoint(self, task_id: str, message: str) -> str:
        """Stage everything not ignored and commit it; return the commit id or "no change"."""
        if (
            not isinstance(message, str)
            or not message.strip()
            or "\x00" in message
            or len(message.encode("utf-8")) > _MAX_MESSAGE_BYTES
        ):
            raise WorkspaceInvalidInput("commit message must be non-blank text up to 4 KiB")
        with self._locked():
            record = self._active(task_id)
            self._git_text(self._base(record), ["add", "-A"])
            staged = self._git(
                self._base(record),
                ["diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv"],
            )
            if staged.returncode == 0:
                return NO_CHANGE
            if staged.returncode != 1:
                raise GitCommandError(f"git diff --cached failed: {_printable(staged.stderr)}")
            self._git_text(self._base(record), ["commit", "-m", message])
            head = self._git_text(self._base(record), ["rev-parse", "--verify", "HEAD"]).strip()
            if _COMMIT_ID.fullmatch(head) is None:
                raise GitCommandError("git did not return a commit id")
            return head

    def inspect(self, task_id: str) -> WorkspaceInspection:
        """Return bounded status, commits, diff stat and patch against the base."""
        record = self._active(task_id)
        cap = self._settings.inspect_max_bytes
        base = self._base(record)
        head = self._git_text(base, ["rev-parse", "--verify", "HEAD"]).strip()
        status = self._git_capped(
            base, ["status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=all"]
        )
        commits = self._git_capped(
            base,
            ["log", "-n", "200", "--format=%H %s", f"{record.base_commit}..HEAD"],
        )
        stat_result = self._git_capped(
            base,
            [
                "diff",
                "--stat",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--ignore-submodules=all",
                record.base_commit,
            ],
        )
        diff_result = self._git_capped(
            base,
            [
                "diff",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--ignore-submodules=all",
                record.base_commit,
            ],
        )
        return WorkspaceInspection(
            task_id=task_id,
            branch=record.branch,
            base_commit=record.base_commit,
            head_commit=head,
            status=_decode(status[0][:cap]),
            commits=_decode(commits[0][:cap]),
            diff_stat=_decode(stat_result[0][:cap]),
            diff=_decode(diff_result[0][:cap]),
            status_truncated=status[1] or len(status[0]) > cap,
            commits_truncated=commits[1] or len(commits[0]) > cap,
            diff_stat_truncated=stat_result[1] or len(stat_result[0]) > cap,
            diff_truncated=diff_result[1] or len(diff_result[0]) > cap,
        )

    def remove(self, task_id: str) -> None:
        """Remove the worktree when it has no uncommitted changes. The branch is kept."""
        _require_id(task_id, "task_id")
        with self._locked():
            record = self._load_record(task_id)
            if record is None:
                raise WorkspaceNotFound("no workspace is recorded for this Task")
            if record.state != "ACTIVE":
                return
            self._require_same_project(record)
            if not os.path.lexists(record.workspace_path) and not record.git_dir.exists():
                self._write_record(record, state="REMOVED")
                return
            self._verify(record)
            status = self._git(
                self._base(record),
                ["status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=all"],
            )
            if status.returncode != 0:
                raise GitCommandError(f"git status failed: {_printable(status.stderr)}")
            if status.stdout.strip() or status.stdout_truncated:
                raise WorkspaceDirtyError("the workspace has uncommitted changes")
            # Embedded repositories are committed as bare gitlinks and their own state is not
            # inspected (that would run git against untrusted nested configuration), so a
            # worktree holding one is not removed automatically.
            staged = self._git(self._base(record), ["ls-files", "--stage", "-z"], cap=4_194_304)
            if staged.returncode != 0 or staged.stdout_truncated:
                raise GitCommandError(f"git ls-files failed: {_printable(staged.stderr)}")
            if any(entry.startswith(b"160000 ") for entry in staged.stdout.split(b"\x00")):
                raise WorkspaceDirtyError("the workspace holds an embedded repository")
            nested = _find_nested_git(record.workspace_path)
            if nested is not None:
                raise WorkspaceDirtyError(f"the workspace holds a nested repository: {nested}")
            # The cleanliness check above is the Harness's own: `worktree remove` would run
            # `git status` against the untrusted workspace `.git` file, so it is forced.
            self._git_text(
                ["--git-dir", str(record.repository_git_dir)],
                ["worktree", "remove", "--force", str(record.workspace_path)],
                cwd=self._home,
            )
            self._write_record(record, state="REMOVED")

    # ---- verification -------------------------------------------------------------------

    def _active(self, task_id: str) -> WorkspaceRecord:
        _require_id(task_id, "task_id")
        record = self._load_record(task_id)
        if record is None or record.state != "ACTIVE":
            raise WorkspaceNotFound("no active workspace is recorded for this Task")
        self._require_same_project(record)
        self._verify(record)
        return record

    def _require_same_project(self, record: WorkspaceRecord) -> None:
        if (
            record.project_id != self._project.project_id
            or record.repository_path != self._project.repository_path
            or record.base_branch != self._project.base_branch
        ):
            raise WorkspaceConflict("the recorded workspace belongs to other project settings")

    def _verify(self, record: WorkspaceRecord) -> None:
        """Integrity check run before every operation."""
        if self._project_namespace is not None:
            identities = (
                record.repository_identity,
                record.repository_git_dir_identity,
                record.workspace_identity,
                record.git_dir_identity,
            )
            if any(identity is None for identity in identities):
                raise WorkspaceIntegrityError("Product workspace has no retained identity binding")
            paths = (
                record.repository_path,
                record.repository_git_dir,
                record.workspace_path,
                record.git_dir,
            )
            for path, expected in zip(paths, identities, strict=True):
                if _directory_identity(path) != expected:
                    raise WorkspaceIntegrityError("Product workspace directory identity changed")
            self._verify_source_repository_locator(record)
        try:
            info = os.lstat(record.workspace_path)
        except OSError as error:
            raise WorkspaceIntegrityError("workspace directory is missing") from error
        if not stat.S_ISDIR(info.st_mode):
            raise WorkspaceIntegrityError("workspace path is not a directory")
        if not record.git_dir.is_dir() or record.git_dir.is_symlink():
            raise WorkspaceIntegrityError("recorded worktree git directory is missing")
        if self._read_gitfile(record.workspace_path) != record.git_dir:
            raise WorkspaceIntegrityError("workspace .git file no longer names the recorded gitdir")
        self._check_config(record.git_dir)

    def _verify_source_repository_locator(self, record: WorkspaceRecord) -> None:
        """Require a working tree's current .git locator to resolve to its recorded git dir."""
        locator = record.repository_path / ".git"
        try:
            info = os.lstat(locator)
        except FileNotFoundError:
            # A bare repository has its Git directory at the repository root and no .git entry.
            if record.repository_git_dir != record.repository_path:
                raise WorkspaceIntegrityError("source repository Git locator is missing")
        except OSError as error:
            raise WorkspaceIntegrityError("source repository Git locator is unavailable") from error
        else:
            if stat.S_ISLNK(info.st_mode):
                raise WorkspaceIntegrityError("source repository Git locator is a symlink")
            if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise WorkspaceIntegrityError(
                    "source repository Git locator is not a directory or file"
                )
            if stat.S_ISDIR(info.st_mode):
                _directory_identity(locator)

        try:
            current_git_dir = self._repository_git_dir()
        except WorkspaceError as error:
            raise WorkspaceIntegrityError("source repository Git locator is invalid") from error
        if current_git_dir != record.repository_git_dir:
            raise WorkspaceIntegrityError("source repository Git locator changed")

    def _read_gitfile(self, workspace: Path) -> Path:
        try:
            descriptor = os.open(workspace / ".git", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as error:
            raise WorkspaceIntegrityError(
                "workspace .git is missing or not a plain file"
            ) from error
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise WorkspaceIntegrityError("workspace .git is not a regular file")
            data = os.read(descriptor, _MAX_GITFILE_BYTES + 1)
        finally:
            os.close(descriptor)
        if len(data) > _MAX_GITFILE_BYTES:
            raise WorkspaceIntegrityError("workspace .git file is too large")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise WorkspaceIntegrityError("workspace .git file is not text") from error
        if not text.startswith("gitdir: ") or text.count("\n") > 1 or "\x00" in text:
            raise WorkspaceIntegrityError("workspace .git file has an unexpected format")
        target = text[len("gitdir: ") :].rstrip("\n")
        if not target.startswith("/") or str(Path(target)) != target or ".." in Path(target).parts:
            raise WorkspaceIntegrityError("workspace .git file names a non-canonical path")
        return Path(target)

    def _check_config(self, git_dir: Path) -> None:
        """Refuse a repository whose effective config defines filters, diff or merge programs."""
        result = self._git(["--git-dir", str(git_dir)], ["config", "--list", "-z"], cwd=self._home)
        if result.returncode != 0 or result.stdout_truncated:
            raise GitCommandError(f"git config --list failed: {_printable(result.stderr)}")
        for entry in result.stdout.split(b"\x00"):
            if not entry:
                continue
            key = entry.split(b"\n", 1)[0].decode("utf-8", "replace")
            if _config_key_is_unsafe(key):
                raise UnsafeRepositoryConfig(
                    "repository configuration defines a filter, diff command or merge driver: "
                    + key.encode("ascii", "backslashreplace").decode("ascii")
                )

    def _repository_git_dir(self) -> Path:
        repository = self._project.repository_path
        if not repository.is_dir():
            raise WorkspaceInvalidInput("repository_path is not a directory")
        result = self._git(
            [],
            ["-C", str(repository), "rev-parse", "--absolute-git-dir", "--git-common-dir"],
            cwd=self._home,
        )
        lines = result.stdout.decode("utf-8", "replace").splitlines()
        if result.returncode != 0 or len(lines) != 2:
            raise WorkspaceInvalidInput(
                f"repository_path is not a usable git repository: {_printable(result.stderr)}"
            )
        git_dir = Path(lines[0]).resolve()
        common = (repository / lines[1]).resolve()
        if git_dir != common:
            raise WorkspaceInvalidInput("repository_path must be a main working tree")
        return git_dir

    # ---- git ----------------------------------------------------------------------------

    def _base(self, record: WorkspaceRecord) -> list[str]:
        return ["--git-dir", str(record.git_dir), "--work-tree", str(record.workspace_path)]

    def _command(self, location: Sequence[str], arguments: Sequence[str]) -> list[str]:
        settings = self._settings
        return [
            self._git_binary,
            *location,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.attributesFile=/dev/null",
            "-c",
            "core.excludesFile=/dev/null",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            "gc.auto=0",
            "-c",
            "maintenance.auto=false",
            "-c",
            "protocol.allow=never",
            "-c",
            "submodule.recurse=false",
            "-c",
            "worktree.useRelativePaths=false",
            "-c",
            f"user.name={settings.identity_name}",
            "-c",
            f"user.email={settings.identity_email}",
            *arguments,
        ]

    def _git(
        self,
        location: Sequence[str],
        arguments: Sequence[str],
        *,
        cwd: Path | None = None,
        cap: int = _DEFAULT_CAPTURE_BYTES,
    ) -> _Result:
        command = self._command(location, arguments)
        working = cwd if cwd is not None else self._home
        if "--work-tree" in location:
            working = Path(location[location.index("--work-tree") + 1])
        try:
            process = subprocess.Popen(
                command,
                cwd=working,
                env=self._env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                close_fds=True,
                start_new_session=True,
                # The checkout must satisfy the workspace file policy (no group/other-writable
                # directories) whatever umask the operator's shell passed to the owner.
                umask=0o077,
            )
        except OSError as error:
            raise GitCommandError(f"git could not be started: {error.strerror}") from error
        assert process.stdout is not None and process.stderr is not None
        out = _Capture(process.stdout, cap)
        err = _Capture(process.stderr, _ERROR_TEXT_BYTES)
        out.start()
        err.start()
        try:
            returncode = process.wait(timeout=self._settings.command_timeout_seconds)
        except subprocess.TimeoutExpired as error:
            _kill_group(process.pid)
            process.wait()
            raise GitCommandError("git command timed out") from error
        finally:
            _kill_group(process.pid)
            out.join(5)
            err.join(5)
            process.stdout.close()
            process.stderr.close()
        return _Result(returncode, bytes(out.data), out.truncated, bytes(err.data))

    def _git_ok(self, location: Sequence[str], arguments: Sequence[str]) -> bool:
        return self._git(location, arguments).returncode == 0

    def _git_text(
        self, location: Sequence[str], arguments: Sequence[str], *, cwd: Path | None = None
    ) -> str:
        result = self._git(location, arguments, cwd=cwd)
        if result.returncode != 0:
            raise GitCommandError(
                f"git {arguments[0]} failed ({result.returncode}): {_printable(result.stderr)}"
            )
        return result.stdout.decode("utf-8", "replace")

    def _git_capped(self, location: Sequence[str], arguments: Sequence[str]) -> tuple[bytes, bool]:
        cap = self._settings.inspect_max_bytes
        result = self._git(location, arguments, cap=cap + 1)
        if result.returncode != 0 and not result.stdout_truncated:
            raise GitCommandError(
                f"git {arguments[0]} failed ({result.returncode}): {_printable(result.stderr)}"
            )
        return result.stdout, result.stdout_truncated

    # ---- records ------------------------------------------------------------------------

    @contextmanager
    def _locked(self) -> Iterator[None]:
        descriptor = os.open(self._lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    def _record_path(self, task_id: str) -> Path:
        return self._records / f"{task_id}.json"

    def _branch_name(self, task_id: str) -> str:
        if self._project_namespace is None:
            return f"harness/{task_id}"
        project_hash = hashlib.sha256(self._project_namespace.encode("utf-8")).hexdigest()
        task_hash = hashlib.sha256(task_id.encode("utf-8")).hexdigest()
        return f"harness/{project_hash}/{task_hash}"

    def _write_record(self, record: WorkspaceRecord, state: str | None = None) -> None:
        payload = {
            "schema_version": 1,
            "state": state if state is not None else record.state,
            "task_id": record.task_id,
            "project_id": record.project_id,
            "repository_path": str(record.repository_path),
            "repository_git_dir": str(record.repository_git_dir),
            "git_dir": str(record.git_dir),
            "workspace_path": str(record.workspace_path),
            "branch": record.branch,
            "base_branch": record.base_branch,
            "base_commit": record.base_commit,
        }
        if self._project_namespace is not None:
            identities = {
                "workspace_identity": record.workspace_identity,
                "git_dir_identity": record.git_dir_identity,
                "repository_identity": record.repository_identity,
                "repository_git_dir_identity": record.repository_git_dir_identity,
            }
            if any(identity is None for identity in identities.values()):
                raise WorkspaceIntegrityError("Product workspace identity binding is incomplete")
            payload.update(
                {
                    name: _identity_payload(identity)
                    for name, identity in identities.items()
                    if identity is not None
                }
            )
        data = json.dumps(payload, sort_keys=True).encode("ascii")
        target = self._record_path(record.task_id)
        temporary = self._records / f".{record.task_id}.tmp"
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600
        )
        try:
            os.write(descriptor, data)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temporary, target)
        directory = os.open(self._records, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _load_record(self, task_id: str) -> WorkspaceRecord | None:
        path = self._record_path(task_id)
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return None
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise WorkspaceIntegrityError("workspace record is a symlink") from error
            raise
        try:
            data = os.read(descriptor, _MAX_RECORD_BYTES + 1)
        finally:
            os.close(descriptor)
        try:
            if len(data) > _MAX_RECORD_BYTES:
                raise ValueError("record too large")
            payload = json.loads(data)
            expected_keys = (
                _RECORD_KEYS | _PRODUCT_IDENTITY_KEYS
                if self._project_namespace is not None
                else _RECORD_KEYS
            )
            if not isinstance(payload, dict) or set(payload) != expected_keys:
                raise ValueError("unexpected record keys")
            if payload["schema_version"] != 1 or payload["state"] not in {"ACTIVE", "REMOVED"}:
                raise ValueError("unsupported record")
            if any(not isinstance(payload[key], str) for key in _RECORD_KEYS - {"schema_version"}):
                raise ValueError("record field is not text")
            record = WorkspaceRecord(
                task_id=payload["task_id"],
                project_id=payload["project_id"],
                repository_path=Path(payload["repository_path"]),
                repository_git_dir=Path(payload["repository_git_dir"]),
                git_dir=Path(payload["git_dir"]),
                workspace_path=Path(payload["workspace_path"]),
                branch=payload["branch"],
                base_branch=payload["base_branch"],
                base_commit=payload["base_commit"],
                workspace_identity=(
                    _identity_from_payload(payload["workspace_identity"])
                    if self._project_namespace is not None
                    else None
                ),
                git_dir_identity=(
                    _identity_from_payload(payload["git_dir_identity"])
                    if self._project_namespace is not None
                    else None
                ),
                repository_identity=(
                    _identity_from_payload(payload["repository_identity"])
                    if self._project_namespace is not None
                    else None
                ),
                repository_git_dir_identity=(
                    _identity_from_payload(payload["repository_git_dir_identity"])
                    if self._project_namespace is not None
                    else None
                ),
                state=payload["state"],
            )
            _require_id(record.task_id, "task_id")
            if (
                record.task_id != task_id
                or record.workspace_path != self._workspaces / task_id
                or record.branch != self._branch_name(task_id)
                or _COMMIT_ID.fullmatch(record.base_commit) is None
                or not record.repository_git_dir.is_absolute()
                or record.git_dir.parent != record.repository_git_dir / "worktrees"
            ):
                raise ValueError("record does not match its Task")
        except (ValueError, WorkspaceInvalidInput) as error:
            raise WorkspaceIntegrityError(f"workspace record is invalid: {error}") from error
        return record


def _find_nested_git(workspace: Path) -> str | None:
    """Return the relative path of the first `.git` entry (file or directory, ignored or not)
    below the workspace root, or None. Symlinks are never followed. A tree too large to scan
    counts as a hit, so removal stays fail-closed."""
    pending = [workspace]
    seen = 0
    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    seen += 1
                    if seen > _MAX_SCAN_ENTRIES:
                        return "<tree too large to scan>"
                    if directory == workspace and entry.name == ".git":
                        continue
                    relative = os.path.relpath(entry.path, workspace)
                    if entry.name == ".git":
                        return relative.encode("ascii", "backslashreplace").decode("ascii")
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
        except OSError:
            return "<unreadable directory>"
    return None


def _directory_identity(path: Path) -> tuple[int, int]:
    """Return bounded device/inode identity after no-follow validation of every path part."""
    if not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts:
        raise WorkspaceIntegrityError("workspace directory path is not canonical")
    current = Path(path.anchor)
    identity: tuple[int, int] | None = None
    for part in path.parts[1:]:
        current = current / part
        try:
            info = os.lstat(current)
        except OSError as error:
            raise WorkspaceIntegrityError("a bound workspace directory is unavailable") from error
        if not stat.S_ISDIR(info.st_mode):
            raise WorkspaceIntegrityError("a bound workspace path is not a real directory")
        if not (
            0 <= info.st_dev <= _MAX_FILESYSTEM_IDENTITY
            and 0 <= info.st_ino <= _MAX_FILESYSTEM_IDENTITY
        ):
            raise WorkspaceIntegrityError("workspace filesystem identity is outside its bound")
        identity = (info.st_dev, info.st_ino)
    if identity is None:
        try:
            info = os.lstat(current)
        except OSError as error:
            raise WorkspaceIntegrityError("a bound workspace directory is unavailable") from error
        if not stat.S_ISDIR(info.st_mode):
            raise WorkspaceIntegrityError("a bound workspace path is not a real directory")
        if not (
            0 <= info.st_dev <= _MAX_FILESYSTEM_IDENTITY
            and 0 <= info.st_ino <= _MAX_FILESYSTEM_IDENTITY
        ):
            raise WorkspaceIntegrityError("workspace filesystem identity is outside its bound")
        identity = (info.st_dev, info.st_ino)
    return identity


def _identity_payload(identity: tuple[int, int]) -> dict[str, int]:
    return {"device": identity[0], "inode": identity[1]}


def _identity_from_payload(value: object) -> tuple[int, int]:
    if not isinstance(value, dict) or set(value) != {"device", "inode"}:
        raise ValueError("workspace filesystem identity has an invalid shape")
    device = value["device"]
    inode = value["inode"]
    if (
        type(device) is not int
        or type(inode) is not int
        or not 0 <= device <= _MAX_FILESYSTEM_IDENTITY
        or not 0 <= inode <= _MAX_FILESYSTEM_IDENTITY
    ):
        raise ValueError("workspace filesystem identity is outside its bound")
    return device, inode


def _ensure_private_dir(path: Path) -> None:
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode):
        raise WorkspaceInvalidInput("a Harness workspace directory is not a directory")
    os.chmod(path, 0o700)


def _require_existing_private_dir(path: Path) -> None:
    try:
        info = os.lstat(path)
    except OSError as error:
        raise WorkspaceInvalidInput(
            "a required Harness workspace directory is unavailable"
        ) from error
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise WorkspaceInvalidInput("a required Harness workspace directory is unsafe")
