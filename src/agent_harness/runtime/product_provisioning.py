"""Explicit infrastructure-only provisioning for a new Product Runtime root."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from agent_harness.contracts.common import OpaqueId
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_resources import (
    _STORE_FORMATS,
    ProductRuntimePaths,
    _check_resource_directories,
    _developer_tool_bindings_identity,
    _preflight_file,
    _preflight_sqlite,
    derive_product_runtime_paths,
)
from agent_harness.state.sqlite_artifacts import SQLiteArtifactContentStore
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.sqlite_execution import SQLiteExecutionStore
from agent_harness.state.sqlite_invocations import SQLiteProviderInvocationStore
from agent_harness.state.sqlite_product_catalog import SQLiteProductCatalog
from agent_harness.state.sqlite_product_submissions import SQLiteProductSubmissionStore
from agent_harness.state.sqlite_product_task_cancellations import (
    SQLiteProductTaskCancellationStore,
)
from agent_harness.state.sqlite_product_task_resumes import SQLiteProductTaskResumeStore
from agent_harness.state.sqlite_runtime_control import SQLiteRuntimeControlStore
from agent_harness.state.sqlite_tasks import SQLiteTaskStore

_ID = TypeAdapter(OpaqueId)
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


class ProductRuntimeProvisionError(Exception):
    """The explicit infrastructure provisioning request could not be completed."""


class ProductRuntimeProvisionTargetExists(ProductRuntimeProvisionError):
    """Provisioning refuses any existing target without inspecting or modifying it."""


@dataclass(frozen=True)
class ProductRuntimeProvisionResult:
    state_root: Path
    runtime_id: str
    ready_for_start: bool = False


def provision_product_runtime_infrastructure(
    state_root: Path, runtime_id: str
) -> ProductRuntimeProvisionResult:
    """Create empty Product stores and fixed directories at one absent target.

    This operation deliberately does not write a Product manifest or catalog records. The
    resulting root is not start-ready until explicit Project, repository, Role, Agent and
    manifest setup has been completed separately.
    """
    if not isinstance(state_root, Path) or not state_root.is_absolute():
        raise ProductRuntimeProvisionError("state root must be an absolute path")
    if ".." in state_root.parts or not state_root.name:
        raise ProductRuntimeProvisionError("state root path is invalid")
    try:
        checked_runtime_id = _ID.validate_python(runtime_id)
        parent = state_root.parent
        parent_identity = _safe_parent(parent)
    except (ValidationError, OSError, RuntimeError, ValueError, TypeError) as error:
        raise ProductRuntimeProvisionError("provisioning input is invalid") from error
    try:
        if state_root.parent != parent or state_root.resolve(strict=False) != state_root:
            raise ProductRuntimeProvisionError("state root path must be canonical")
    except (OSError, RuntimeError) as error:
        raise ProductRuntimeProvisionError("state root path cannot be checked safely") from error
    try:
        state_root.lstat()
    except FileNotFoundError:
        pass
    except OSError as error:
        raise ProductRuntimeProvisionError("target metadata cannot be checked safely") from error
    else:
        raise ProductRuntimeProvisionTargetExists("target already exists")

    stage: Path | None = None
    try:
        stage = Path(tempfile.mkdtemp(prefix=".product-runtime-provision-", dir=parent))
        stage.chmod(0o700)
        paths = derive_product_runtime_paths(stage)
        _initialize_empty_root(paths, checked_runtime_id)
        _validate_initialized_root(paths, checked_runtime_id)
        _require_same_parent(parent, parent_identity)
        _rename_directory_noreplace(stage, state_root)
        stage = None
        return ProductRuntimeProvisionResult(state_root, checked_runtime_id)
    except ProductRuntimeProvisionError:
        raise
    except Exception as error:
        raise ProductRuntimeProvisionError(
            "Product infrastructure could not be provisioned"
        ) from error
    finally:
        if stage is not None:
            shutil.rmtree(stage)


def _safe_parent(parent: Path) -> tuple[int, int]:
    if not parent.is_absolute() or parent.resolve(strict=True) != parent:
        raise ValueError("parent path must be canonical")
    info = parent.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        raise ValueError("parent directory metadata is unsafe")
    return info.st_dev, info.st_ino


def _require_same_parent(parent: Path, identity: tuple[int, int]) -> None:
    current = _safe_parent(parent)
    if current != identity:
        raise ProductRuntimeProvisionError("state root parent changed during provisioning")


def _initialize_empty_root(paths: ProductRuntimePaths, runtime_id: str) -> None:
    paths.state_root.chmod(0o700)
    paths.runner_locks.mkdir(mode=0o700)
    paths.runner_quota_waits.mkdir(mode=0o700)
    paths.runner_quota_observation_retries.mkdir(mode=0o700)
    paths.projects.mkdir(mode=0o700)
    paths.developer_tool_bindings.mkdir(mode=0o700)

    configuration = SQLiteConfigurationStore(paths.configuration)
    SQLiteProductCatalog(paths.product_catalog, test_only_opt_in=False)
    execution = SQLiteExecutionStore(paths.execution, configuration)
    invocations = SQLiteProviderInvocationStore(paths.invocations, execution, format_version=4)
    artifacts = SQLiteArtifactContentStore(paths.artifacts)
    SQLiteProductSubmissionStore.initialize(paths.product_submissions)
    SQLiteProductTaskResumeStore.initialize(paths.product_task_resumes)
    SQLiteProductTaskCancellationStore.initialize(paths.product_task_cancellations)
    SQLiteTaskStore(
        paths.tasks,
        configuration,
        execution,
        invocation_history=invocations,
        content_store=artifacts,
    )
    SQLiteRuntimeControlStore(
        paths.runtime_control,
        runtime_id,
        mode="PRODUCT_DISPATCH",
    )
    for database in paths.state_root.glob("*.sqlite"):
        database.chmod(0o600)
    owner_lock = LocalOwnerLock(paths.state_root)
    owner_lock.acquire()
    owner_lock.close()


def _validate_initialized_root(paths: ProductRuntimePaths, runtime_id: str) -> None:
    for store_format in _STORE_FORMATS:
        path = paths.state_root / store_format.filename
        identity = _preflight_file(path)
        _preflight_sqlite(path, identity, store_format, runtime_id)
    _check_resource_directories(paths, (), allow_missing=False)
    if _developer_tool_bindings_identity(paths.developer_tool_bindings) is None:
        raise ProductRuntimeProvisionError("Developer binding directory is missing")
    lock = paths.state_root / "runtime-owner.lock"
    info = lock.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_nlink != 1
    ):
        raise ProductRuntimeProvisionError("owner lock metadata is unsafe")


def _rename_directory_noreplace(source: Path, target: Path) -> None:
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ProductRuntimeProvisionError("atomic no-replace publication is unavailable")
    try:
        renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError as error:
        raise ProductRuntimeProvisionError(
            "atomic no-replace publication is unavailable"
        ) from error
    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int
    result = renameat2(
        _AT_FDCWD,
        os.fsencode(source),
        _AT_FDCWD,
        os.fsencode(target),
        _RENAME_NOREPLACE,
    )
    if result == 0:
        return
    error_number = ctypes.get_errno()
    if error_number == errno.EEXIST:
        raise ProductRuntimeProvisionTargetExists("target already exists")
    raise OSError(error_number, "atomic publication failed")
