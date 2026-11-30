from __future__ import annotations

import asyncio
import contextlib
import fcntl
import hashlib
import json
import multiprocessing
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Awaitable, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, TypedDict, cast

import pytest
from codex_credential_support import seed_eligible
from product_runner_support import reading
from test_codex_process_use import _manager_root_identity, _observation_v2
from test_codex_process_use_recovery import _manager_snapshot
from test_product_owner_operation import _joined as _owner_operation_joined
from test_product_owner_operation import _streams as _owner_operation_streams

import agent_harness.providers.codex.unit_stopper as unit_stopper
import agent_harness.runtime.product_owner as product_owner
import agent_harness.runtime.product_owner_operation as product_owner_operation
import agent_harness.runtime.product_owner_process as product_owner_process
import agent_harness.runtime.product_recovery as product_recovery
import agent_harness.runtime.product_resources as product_resources
import agent_harness.runtime.product_startup as product_startup
from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    AttemptRecord,
    GlobalInstructionBundle,
    ProjectDefinition,
    ProviderExecutionRequest,
    RoleDefinition,
    RunScope,
)
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.contracts.runtime import (
    RuntimeCommand,
    RuntimeExecutionBasis,
    RuntimeOwnerIdentity,
)
from agent_harness.core.command_sandbox import CommandSpec
from agent_harness.core.developer_tools import DeveloperToolPolicy, current_policy_granted
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    AdapterContext,
    BoundaryProof,
    ProcessBoundary,
    ProcessBoundaryContext,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
    QuotaReading,
    RunnerBusy,
    RunnerRefused,
)
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.core.workspace_files import WorkspaceFilePolicy
from agent_harness.core.workspaces import WorkspaceManager
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.base import DispatchHandoffResult
from agent_harness.providers.codex.adapter import CodexAppServerAdapter, CodexNonProviderError
from agent_harness.providers.codex.cgroup_v2 import (
    CgroupSubtreePopulatedNonempty,
    CgroupV2SubtreeSnapshot,
)
from agent_harness.providers.codex.client import (
    AppServerReader,
    AppServerStdin,
    AppServerStreams,
    ExternalAppServerClient,
    OutgoingVerdict,
)
from agent_harness.providers.codex.launch import (
    ProfileLock,
    acquire_profile_lock_only,
)
from agent_harness.providers.codex.manager_context import (
    ExactUnitStopUncertainError,
    ManagerAnchorSnapshot,
    PinnedManagerAnchor,
    PrelaunchManagerRoot,
    _ExactUnitStopCapability,
)
from agent_harness.providers.codex.process_supervisor import (
    LifecycleResult,
    ProcessScopeSupervisor,
    Resolution,
    ScopeResolutionRequest,
)
from agent_harness.providers.codex.process_use import (
    CgroupSubtreePopulatedEmpty,
    TaskAttemptProcessUseIntentV2,
    UnitPresentActiveObservation,
    UnitPresentStoppedObservation,
    build_process_use_intent_v2,
    encode_observed_process_use_v2,
    expected_unit_description,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    load_recovery_capsule,
)
from agent_harness.providers.codex.runner import CodexRunnerSettings
from agent_harness.providers.codex.unit_observer import ExactUnitObservationError
from agent_harness.runtime.local import (
    LocalOwnerLock,
    LocalOwnerLockContended,
    read_current_process_identity,
)
from agent_harness.runtime.product_control import (
    ProductRuntimeCommandError,
    ProductRuntimeCommandService,
)
from agent_harness.runtime.product_generation import (
    ProductRuntimeGeneration,
    ProductRuntimeGenerationError,
    _ProductGenerationOperationSource,
    _ProductRuntimeTestComposition,
)
from agent_harness.runtime.product_launch_binding import (
    ProductRuntimeLaunchBinding,
    product_runtime_resource_digest,
)
from agent_harness.runtime.product_offline_composition import (
    ProductOfflineComposition,
    prepare_fake_app_server,
)
from agent_harness.runtime.product_owner_operation import (
    OwnerOperationLaunchEvidence,
    OwnerScopeSupervisor,
    ProductOwnerOperationCoordinator,
    ProductOwnerOperationError,
    ProductOwnerOperationPins,
    ProductOwnerOperationPinSet,
    QuotaOwnerOperation,
    TaskOwnerOperation,
    _OwnerOperationBinding,
)
from agent_harness.runtime.product_process_controller import (
    ProductRuntimeProcessCommandResult,
    ProductRuntimeProcessController,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_process_use_requests import (
    HeldProfileLockIdentity,
    ProcessUseLaunchPlacement,
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
    QuotaProcessUseLaunchRequest,
    TaskProcessUseLaunchRequest,
)
from agent_harness.runtime.product_resources import (
    ProductResourceBindingError,
    ProductResourcePathError,
    ProductResourceStoreError,
    ProductRuntimeResourceFactory,
    ProductRuntimeResources,
    _configuration_settings,
)
from agent_harness.runtime.product_scheduler import ProductSchedulerTurn
from agent_harness.runtime.product_startup import (
    ProductRuntimeStartupError,
    start_product_runtime,
)
from agent_harness.state.invocations import (
    InvocationStoreConflict,
    ProviderInvocationKey,
    ProviderInvocationPlan,
    ProviderProcessUseEventInput,
)
from agent_harness.state.product_catalog import (
    CatalogAgent,
    CatalogProfile,
    CatalogRole,
    ProjectRepositoryRecord,
)
from agent_harness.state.runtime_control import (
    BeginStop,
    ClaimStart,
    ConfirmStop,
    Ready,
    RegisterCommand,
    RequireRecovery,
    RuntimeControlCommandCursor,
    RuntimeControlCommandPage,
    RuntimeControlOperation,
    RuntimeControlReceipt,
    RuntimeControlWriteRequest,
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
from agent_harness.state.tasks import TaskKey


async def _cancel_when_proof_starts(task: asyncio.Task[Any], proof_waiting: asyncio.Event) -> None:
    await proof_waiting.wait()
    task.cancel()


RUNTIME = "runtime.local"
ROLE = "role.developer"
PROJECTS = ("project.alpha", "project.beta")
_TEST_RESOURCE_DIGEST = "d" * 64


def _provider_runtime_config() -> dict[str, object]:
    return {
        "format": "agent-harness-product-provider-runtime-v1",
        "provider_id": "provider.codex",
        "settings": {
            "codex_binary": "/usr/bin/codex",
            "profiles_root": "/home/test/profiles",
            "path": "/usr/bin:/bin",
            "busctl_binary": "/usr/bin/busctl",
            "scope": {
                "systemd_run": "/usr/bin/systemd-run",
                "systemctl": "/usr/bin/systemctl",
                "env_binary": "/usr/bin/env",
                "launcher_path": "/usr/bin:/bin",
                "runtime_dir": "/run/user/1000",
                "cgroup_root": "/sys/fs/cgroup",
                "command_timeout": 10,
                "stop_timeout": 10,
                "kill_wait": 5,
                "join_timeout": 10,
                "poll_interval": 0.02,
            },
            "client_limits": {
                "max_line_bytes": 1048576,
                "stderr_ring_bytes": 65536,
                "max_buffered_notifications": 256,
                "max_pending_calls": 256,
                "max_abandoned_calls": 1024,
                "max_concurrent_server_requests": 32,
                "default_call_timeout": 30,
                "handshake_timeout": 30,
                "server_request_timeout": 60,
                "close_grace": 5,
                "term_wait": 5,
                "kill_wait": 5,
                "exit_drain": 0.5,
            },
        },
    }


def _write_provider_runtime_config(
    root: Path,
    value: dict[str, object] | str | None = None,
) -> str:
    payload = (
        value.encode("ascii")
        if isinstance(value, str)
        else json.dumps(
            value if value is not None else _provider_runtime_config(), separators=(",", ":")
        ).encode("ascii")
    )
    path = root / "product-provider-runtime.json"
    path.write_bytes(payload)
    path.chmod(0o600)
    return hashlib.sha256(payload).hexdigest()


def _git(cwd: Path, *args: str) -> None:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["/usr/bin/git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def _repository(root: Path) -> Path:
    path = root / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "README.md").write_text("fixture\n")
    _git(
        path,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "add",
        "README.md",
    )
    _git(
        path,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-q",
        "-m",
        "initial",
    )
    return path


def _manifest(root: Path, *, projects: tuple[str, ...] = PROJECTS, role_id: str = ROLE) -> None:
    payload = {
        "format": "agent-harness-product-runtime-v1",
        "runtime_id": RUNTIME,
        "projects": [{"project_id": project_id, "role_id": role_id} for project_id in projects],
    }
    path = root / "product-runtime.json"
    path.write_text(json.dumps(payload, separators=(",", ":")))
    path.chmod(0o600)


def _provision(
    root: Path,
    repository: Path,
    *,
    control_mode: str = "PRODUCT_DISPATCH",
    control_runtime_id: str = RUNTIME,
    invocation_version: int = 2,
    role_id: str = ROLE,
) -> None:
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    role = RoleDefinition(
        role_id=role_id,
        revision=1,
        name="Developer" if role_id == ROLE else "Offline test fixture",
    )
    catalog.put_role(CatalogRole(role=role, status="PRODUCT"), None)
    from datetime import UTC, datetime

    catalog.approve_role(
        role_id,
        1,
        actor="user.owner",
        at=datetime(2026, 11, 6, tzinfo=UTC),
        expected_events=0,
    )
    catalog.put_profile(
        CatalogProfile(
            settings_revision=1,
            profile=AccountProfile(
                profile_id="profile.fake",
                revision=1,
                name="Offline Fake",
                provider_id=FakeProviderAdapter.identity.provider_id,
            ),
            profiles_root_ref=str(root / "profiles"),
            enabled=True,
        ),
        None,
    )
    catalog.put_agent(
        CatalogAgent(
            agent=AgentDefinition(
                agent_id="agent.fake",
                revision=1,
                name="Offline Agent",
                role_id=role_id,
                role_revision=1,
                provider_id=FakeProviderAdapter.identity.provider_id,
                profile_id="profile.fake",
            ),
            status="PRODUCT",
        ),
        None,
    )
    for project_id in PROJECTS:
        configuration.save_project_revision(
            ProjectDefinition(
                project_id=project_id,
                config_revision=1,
                name=project_id,
                workspace_ref="task-workspace",
                project_type="software",
                enabled_role_ids=(role_id,),
                enabled_agent_ids=("agent.fake",),
            ),
            None,
        )
        catalog.put_repository(
            ProjectRepositoryRecord(
                project_id=project_id,
                settings_revision=1,
                repository_path=str(repository),
                base_branch="main",
            ),
            None,
        )
    execution = SQLiteExecutionStore(root / "execution.sqlite", configuration)
    invocations = SQLiteProviderInvocationStore(
        root / "invocations.sqlite", execution, format_version=invocation_version
    )
    artifacts = SQLiteArtifactContentStore(root / "artifacts.sqlite")
    SQLiteProductSubmissionStore.initialize(root / "product-submissions.sqlite")
    SQLiteProductTaskResumeStore.initialize(root / "product-task-resumes.sqlite")
    SQLiteProductTaskCancellationStore.initialize(root / "product-task-cancellations.sqlite")
    SQLiteTaskStore(
        root / "tasks.sqlite",
        configuration,
        execution,
        invocation_history=invocations,
        content_store=artifacts,
    )
    SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", control_runtime_id, mode=control_mode
    )
    for database in root.glob("*.sqlite"):
        database.chmod(0o600)
    fixed_directories = [
        root / "runner-locks",
        root / "runner-quota-waits",
        root / "runner-quota-observation-retries",
        root / "projects",
    ]
    for project_id in PROJECTS:
        project_root = root / "projects" / hashlib.sha256(project_id.encode("utf-8")).hexdigest()
        fixed_directories.extend(
            (
                project_root,
                project_root / "workspaces",
                project_root / "workspace-records",
                project_root / "git-home",
                root / "runner-locks" / project_id,
            )
        )
    for directory in fixed_directories:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)


def _valid_root(
    tmp_path: Path,
    *,
    control_mode: str = "PRODUCT_DISPATCH",
    control_runtime_id: str = RUNTIME,
    invocation_version: int = 2,
    role_id: str = ROLE,
) -> Path:
    root = tmp_path / "state"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    repository = _repository(tmp_path)
    _manifest(root, role_id=role_id)
    _provision(
        root,
        repository,
        control_mode=control_mode,
        control_runtime_id=control_runtime_id,
        invocation_version=invocation_version,
        role_id=role_id,
    )
    return root


def _file_hashes(root: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.iterdir()
        if path.is_file() and not path.is_symlink()
    }


def test_existing_factory_composes_only_fake_per_project_resources(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    with sqlite3.connect(resources.paths.invocations) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (4,)
    assert [(binding.project_id, binding.role_id) for binding in resources.bindings] == [
        ("project.alpha", ROLE),
        ("project.beta", ROLE),
    ]
    assert all(binding.runner.project_id == binding.project_id for binding in resources.bindings)
    assert all(binding.runner.role_id == binding.role_id for binding in resources.bindings)
    assert all(isinstance(manager, WorkspaceManager) for manager in resources.workspace_managers)
    assert all(
        manager._settings.path == "/usr/bin:/bin" for manager in resources.workspace_managers
    )
    assert [manager._project_namespace for manager in resources.workspace_managers] == list(
        PROJECTS
    )
    assert not resources.catalog.test_only_opt_in
    assert resources.paths.runner_locks.is_dir()
    assert resources.paths.runner_quota_waits.is_dir()
    assert resources.paths.projects.is_dir()
    assert [manager._workspaces.parent for manager in resources.workspace_managers] == [
        resources.paths.project_workspace_root(project_id) for project_id in PROJECTS
    ]
    agent = resources.catalog.get_agent("agent.fake")
    profile = resources.catalog.get_profile("profile.fake")
    assert agent is not None
    assert profile is not None
    runner = cast(ProductRunner, resources.bindings[0].runner)
    context = AdapterContext(
        task_key=TaskKey(project_id="project.alpha", task_id="task.fake"),
        agent=agent.agent,
        profile=profile.profile,
        workspace_resolver=lambda _reference: root,
    )
    adapter = runner._adapter_factory(context)
    assert isinstance(adapter, FakeProviderAdapter)
    assert adapter.identity.provider_id == "provider.fake"

    async def read_quota() -> QuotaReading:
        return await runner._observer("profile.fake")

    quota = asyncio.run(read_quota())
    assert quota.observation.availability == "UNKNOWN"
    assert quota.observation.billing == "UNKNOWN"
    resources.validate()


def test_existing_factory_migrates_a_valid_v3_intermediate_to_v4(tmp_path: Path) -> None:
    root = _valid_root(tmp_path, invocation_version=3)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    with sqlite3.connect(resources.paths.invocations) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (4,)


def test_existing_factory_retries_v4_migration_from_v3_intermediate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path, invocation_version=2)

    def fail_v4(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected v4 migration interruption")

    monkeypatch.setattr(product_resources, "migrate_provider_invocation_store_v3_to_v4", fail_v4)
    with pytest.raises(ProductResourceBindingError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    with sqlite3.connect(root / "invocations.sqlite") as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (3,)

    monkeypatch.undo()
    ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    with sqlite3.connect(root / "invocations.sqlite") as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (4,)


def test_existing_factory_preflights_all_stores_before_migrating_v2_invocations(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path, invocation_version=2)
    with sqlite3.connect(root / "tasks.sqlite") as connection:
        connection.execute("PRAGMA user_version=99")
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    with sqlite3.connect(root / "invocations.sqlite") as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)


@pytest.mark.parametrize("invocation_version", [2, 3])
def test_existing_factory_can_refuse_invocation_migration_without_writes(
    tmp_path: Path, invocation_version: int
) -> None:
    root = _valid_root(tmp_path, invocation_version=invocation_version)
    before = _file_hashes(root)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(
            root, RUNTIME, allow_invocation_migrations=False
        ).open_existing()
    assert _file_hashes(root) == before


def test_existing_factory_opens_v4_without_invocation_migration_or_writes(tmp_path: Path) -> None:
    root = _valid_root(tmp_path, invocation_version=4)
    before = _file_hashes(root)

    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, allow_invocation_migrations=False
    ).open_existing()

    assert resources.paths.invocations.exists()
    with sqlite3.connect(resources.paths.invocations) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (4,)
    assert _file_hashes(root) == before


def test_parent_launch_binding_uses_metadata_without_opening_other_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    service = ProductRuntimeCommandService(root, RUNTIME)

    def refused(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("parent launch binding opened a non-control store")

    for name in (
        "SQLiteConfigurationStore",
        "SQLiteProductCatalog",
        "SQLiteTaskStore",
        "SQLiteExecutionStore",
        "SQLiteProviderInvocationStore",
        "SQLiteArtifactContentStore",
        "SQLiteProductSubmissionStore",
        "SQLiteProductTaskResumeStore",
        "SQLiteProductTaskCancellationStore",
    ):
        monkeypatch.setattr(product_resources, name, refused)

    binding = service.pin_launch_binding()
    assert len(binding.resource_digest) == 64
    assert binding.provider_runtime_digest == "ABSENT"


def test_parent_and_child_compute_the_same_digest_with_all_fixed_stores(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding()
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    lock = (root / "runtime-owner.lock").stat()

    assert binding.resource_digest == resources.fixed_resource_digest(
        (lock.st_dev, lock.st_ino, lock.st_uid, stat.S_IMODE(lock.st_mode))
    )
    assert isinstance(resources.submissions, SQLiteProductSubmissionStore)
    assert isinstance(resources.task_resumes, SQLiteProductTaskResumeStore)
    assert isinstance(resources.task_cancellations, SQLiteProductTaskCancellationStore)
    assert resources.paths.product_submissions == root / "product-submissions.sqlite"
    assert resources.paths.product_task_resumes == root / "product-task-resumes.sqlite"
    assert resources.paths.product_task_cancellations == root / "product-task-cancellations.sqlite"


def test_missing_resume_store_is_not_created_and_explicit_setup_reopens(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-task-resumes.sqlite"
    control_digest = hashlib.sha256((root / "runtime-control.sqlite").read_bytes()).hexdigest()
    path.unlink()

    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert not path.exists()
    assert hashlib.sha256((root / "runtime-control.sqlite").read_bytes()).hexdigest() == (
        control_digest
    )

    SQLiteProductTaskResumeStore.initialize(path)
    path.chmod(0o600)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert isinstance(resources.task_resumes, SQLiteProductTaskResumeStore)
    assert hashlib.sha256((root / "runtime-control.sqlite").read_bytes()).hexdigest() == (
        control_digest
    )


def test_missing_cancellation_store_is_not_created_and_explicit_setup_reopens(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-task-cancellations.sqlite"
    path.unlink()

    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert not path.exists()

    SQLiteProductTaskCancellationStore.initialize(path)
    path.chmod(0o600)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert isinstance(resources.task_cancellations, SQLiteProductTaskCancellationStore)


@pytest.mark.parametrize("failure", ["wrong-format", "symlink"])
def test_resume_store_preflight_refuses_foreign_or_symlinked_file_without_mutation(
    tmp_path: Path, failure: str
) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-task-resumes.sqlite"
    if failure == "wrong-format":
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA application_id=0")
    else:
        path.unlink()
        path.symlink_to(root / "execution.sqlite")
    before = _file_hashes(root)

    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()

    assert _file_hashes(root) == before


def test_replaced_resume_store_is_detected_by_open_resource_pins(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    lock = (root / "runtime-owner.lock").stat()
    original_digest = resources.fixed_resource_digest(
        (lock.st_dev, lock.st_ino, lock.st_uid, stat.S_IMODE(lock.st_mode))
    )
    path = resources.paths.product_task_resumes
    replacement = tmp_path / "product-task-resumes.replacement.sqlite"
    SQLiteProductTaskResumeStore.initialize(replacement)
    replacement.chmod(0o600)
    os.replace(replacement, path)

    with pytest.raises(ProductResourceStoreError):
        resources.validate_storage()
    assert ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding().resource_digest != (
        original_digest
    )


def test_replaced_cancellation_store_is_detected_by_open_resource_pins(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    lock = (root / "runtime-owner.lock").stat()
    original_digest = resources.fixed_resource_digest(
        (lock.st_dev, lock.st_ino, lock.st_uid, stat.S_IMODE(lock.st_mode))
    )
    path = resources.paths.product_task_cancellations
    replacement = tmp_path / "product-task-cancellations.replacement.sqlite"
    SQLiteProductTaskCancellationStore.initialize(replacement)
    replacement.chmod(0o600)
    os.replace(replacement, path)

    with pytest.raises(ProductResourceStoreError):
        resources.validate_storage()
    assert ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding().resource_digest != (
        original_digest
    )


def test_optional_developer_binding_root_is_pinned_by_parent_and_child(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    resources_without_root = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert resources_without_root.developer_binding_root_identity is None
    assert not resources_without_root.paths.developer_tool_bindings.exists()
    parent_without_root = ProductRuntimeCommandService(root, RUNTIME)
    legacy_binding = parent_without_root.pin_launch_binding()
    binding_root = root / "developer-tool-bindings"
    binding_root.mkdir(mode=0o700)

    with pytest.raises(ProductRuntimeCommandError):
        parent_without_root.pin_launch_binding()

    parent_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding()
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert parent_binding.resource_digest != legacy_binding.resource_digest
    assert resources.developer_binding_root_identity is not None
    provider_settings = resources.provider_runtime_observation.settings
    assert provider_settings is None or provider_settings.developer_policies == ()
    lock = (root / "runtime-owner.lock").stat()
    assert parent_binding.resource_digest == resources.fixed_resource_digest(
        (lock.st_dev, lock.st_ino, lock.st_uid, stat.S_IMODE(lock.st_mode))
    )

    binding_root.rename(root / "developer-tool-bindings.moved")
    binding_root.mkdir(mode=0o700)
    with pytest.raises(ProductResourcePathError):
        resources.validate()


def test_optional_developer_binding_root_requires_private_mode_0700(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    binding_root = root / "developer-tool-bindings"
    binding_root.mkdir(mode=0o750)
    binding_root.chmod(0o750)

    with pytest.raises(ProductResourcePathError, match="metadata is unsafe"):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()


def test_missing_submission_store_is_not_created_and_explicit_setup_reopens(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-submissions.sqlite"
    path.unlink()

    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert not path.exists()

    SQLiteProductSubmissionStore.initialize(path)
    path.chmod(0o600)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert isinstance(resources.submissions, SQLiteProductSubmissionStore)


@pytest.mark.parametrize("failure", ["wrong-format", "symlink"])
def test_submission_store_preflight_refuses_foreign_or_symlinked_file_without_mutation(
    tmp_path: Path, failure: str
) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-submissions.sqlite"
    if failure == "wrong-format":
        with sqlite3.connect(path) as connection:
            connection.execute("PRAGMA application_id=0")
    else:
        path.unlink()
        path.symlink_to(root / "execution.sqlite")
    before = _file_hashes(root)

    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()

    assert _file_hashes(root) == before


def test_replaced_submission_store_is_detected_by_open_resource_pins(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    path = resources.paths.product_submissions
    replacement = tmp_path / "product-submissions.replacement.sqlite"
    SQLiteProductSubmissionStore.initialize(replacement)
    replacement.chmod(0o600)
    os.replace(replacement, path)

    with pytest.raises(ProductResourceStoreError):
        resources.validate_storage()


def test_legacy_cli_version_key_is_accepted_and_ignored() -> None:
    legacy = _provider_runtime_config()
    cast(dict[str, object], legacy["settings"])["cli_version"] = "0.0.0-fake"
    assert _configuration_settings(legacy) == _configuration_settings(_provider_runtime_config())


def test_provider_runtime_config_is_pinned_separately_and_stays_fake_only(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path, invocation_version=4)
    owner_lock = LocalOwnerLock(root).acquire()
    owner_lock.close()
    service = ProductRuntimeCommandService(root, RUNTIME)
    absent = service.pin_launch_binding()
    digest = _write_provider_runtime_config(root)
    binding = service.pin_launch_binding()
    assert binding.resource_digest == absent.resource_digest
    assert binding.provider_runtime_digest == digest

    resources = ProductRuntimeResourceFactory(
        root,
        RUNTIME,
        expected_provider_runtime_digest=digest,
    ).open_existing()
    assert resources.provider_runtime_observation.digest == digest
    assert resources.provider_runtime_observation.settings is not None
    runner = cast(ProductRunner, resources.bindings[0].runner)
    agent = resources.catalog.get_agent("agent.fake")
    profile = resources.catalog.get_profile("profile.fake")
    assert agent is not None and profile is not None
    adapter = runner._adapter_factory(
        AdapterContext(
            task_key=TaskKey(project_id="project.alpha", task_id="task.fake"),
            agent=agent.agent,
            profile=profile.profile,
            workspace_resolver=lambda _reference: root,
        )
    )
    assert isinstance(adapter, FakeProviderAdapter)
    assert adapter.identity.provider_id == "provider.fake"


def test_process_bound_basis_accepts_codex_only_project_agents(tmp_path: Path) -> None:
    root, _command, provider_digest, _binding = _process_bound_start_inputs(tmp_path)
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    for project_id in PROJECTS:
        previous = configuration.get_latest_project(project_id)
        assert previous is not None
        configuration.save_project_revision(
            previous.model_copy(
                update={
                    "config_revision": previous.config_revision + 1,
                    "enabled_agent_ids": ("agent.codex",),
                }
            ),
            previous.config_revision,
        )

    resources = ProductRuntimeResourceFactory(
        root,
        RUNTIME,
        expected_provider_runtime_digest=provider_digest,
        execution_basis="CODEX_PROCESS_BOUND_V1",
    ).open_existing()

    assert tuple(binding.project_id for binding in resources.bindings) == PROJECTS


def test_provider_runtime_binding_mismatch_precedes_store_migration(tmp_path: Path) -> None:
    root = _valid_root(tmp_path, invocation_version=2)
    _write_provider_runtime_config(root)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    before = control.get_head()
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    with sqlite3.connect(root / "invocations.sqlite") as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
    assert control.get_head() == before


def test_provider_runtime_observation_distinguishes_absent_add_remove_and_change(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    loader = product_resources.ProductProviderRuntimeConfigurationLoader(root)
    absent = loader.load()
    assert absent.launch_digest == "ABSENT"
    digest = _write_provider_runtime_config(root)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.revalidate(absent)

    present = loader.load()
    assert present.launch_digest == digest
    (root / "product-provider-runtime.json").unlink()
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.revalidate(present)

    digest = _write_provider_runtime_config(root)
    present = loader.load()
    changed = _provider_runtime_config()
    cast(dict[str, object], changed["settings"])["path"] = "/usr/local/bin:/usr/bin:/bin"
    _write_provider_runtime_config(root, changed)
    assert (
        hashlib.sha256((root / "product-provider-runtime.json").read_bytes()).hexdigest() != digest
    )
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.revalidate(present)


def test_provider_runtime_loader_accepts_inclusive_poll_interval_lower_bound(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    value = _provider_runtime_config()
    settings = cast(dict[str, object], value["settings"])
    scope = cast(dict[str, object], settings["scope"])
    scope["poll_interval"] = 0.001
    _write_provider_runtime_config(root, value)
    observation = product_resources.ProductProviderRuntimeConfigurationLoader(root).load()
    assert observation.settings is not None
    assert observation.settings.scope.poll_interval == 0.001


def test_provider_runtime_settings_retain_bounded_developer_policy_records(
    tmp_path: Path,
) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.alpha",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
        commands=(
            CommandSpec(
                command_id="test.run",
                executable=Path("/usr/bin/gnutrue"),
                arguments=(),
                working_directory=Path("/workspace"),
                timeout_seconds=5,
            ),
        ),
    )
    value = _provider_runtime_config()
    root = tmp_path / "provider-settings"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    settings = cast(dict[str, object], value["settings"])
    _write_provider_runtime_config(root, value)
    default_observation = product_resources.ProductProviderRuntimeConfigurationLoader(root).load()
    assert default_observation.settings is not None
    assert default_observation.settings.developer_policies == ()

    settings["developer_policies"] = [json.loads(policy.policy_json)]
    digest = _write_provider_runtime_config(root, value)
    observation = product_resources.ProductProviderRuntimeConfigurationLoader(root).load()

    assert observation.digest == digest
    assert observation.settings is not None
    assert observation.settings.developer_policies == (policy,)
    assert observation.settings.developer_policies[0].policy_json == policy.policy_json

    unsafe_policy = json.loads(policy.policy_json)
    unsafe_files = cast(dict[str, object], unsafe_policy["files"])
    unsafe_files["read_prefixes"] = ["../outside"]
    settings["developer_policies"] = [unsafe_policy]
    _write_provider_runtime_config(root, value)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        product_resources.ProductProviderRuntimeConfigurationLoader(root).load()

    settings["developer_policies"] = [json.loads(policy.policy_json)] * 33
    _write_provider_runtime_config(root, value)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        product_resources.ProductProviderRuntimeConfigurationLoader(root).load()

    settings["developer_policies"] = [
        json.loads(policy.policy_json),
        json.loads(policy.policy_json),
    ]
    _write_provider_runtime_config(root, value)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        product_resources.ProductProviderRuntimeConfigurationLoader(root).load()


@pytest.mark.parametrize("timeout_seconds", [60, 900])
def test_provider_runtime_rejects_command_timeout_at_or_above_client_limit(
    timeout_seconds: int,
) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.alpha",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
        commands=(
            CommandSpec(
                command_id="pytest-targets",
                executable=Path("/usr/bin/gnutrue"),
                arguments=(),
                working_directory=Path("/workspace"),
                timeout_seconds=timeout_seconds,
            ),
        ),
    )
    value = _provider_runtime_config()
    settings = cast(dict[str, object], value["settings"])
    settings["developer_policies"] = [json.loads(policy.policy_json)]

    with pytest.raises(
        product_resources.ProductProviderRuntimeConfigurationError,
        match=r"^Developer policy command pytest-targets timeout_seconds "
        r"must be less than server_request_timeout$",
    ):
        product_resources.parse_provider_runtime_payload(json.dumps(value).encode("ascii"))


def _provider_policy_reader(
    root: Path, policy: DeveloperToolPolicy
) -> tuple[
    product_resources.ProductProviderRuntimeConfigurationLoader,
    product_resources.ProductProviderRuntimeObservation,
    product_resources.ProductProviderRuntimePolicyGrantReader,
]:
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    value = _provider_runtime_config()
    settings = cast(dict[str, object], value["settings"])
    settings["developer_policies"] = [json.loads(policy.policy_json)]
    _write_provider_runtime_config(root, value)
    loader = product_resources.ProductProviderRuntimeConfigurationLoader(root)
    observation = loader.load()
    return (
        loader,
        observation,
        product_resources.ProductProviderRuntimePolicyGrantReader(loader, observation),
    )


def test_provider_policy_reader_revalidates_exact_and_unknown_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.alpha",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
    )
    loader, observation, reader = _provider_policy_reader(tmp_path / "settings", policy)
    read_count = 0
    original_revalidate = loader.revalidate

    def count_revalidation(pinned: product_resources.ProductProviderRuntimeObservation) -> None:
        nonlocal read_count
        read_count += 1
        original_revalidate(pinned)

    monkeypatch.setattr(loader, "revalidate", count_revalidation)
    assert reader.current_policy_sha256("project.alpha", "snapshot.alpha") == policy.sha256
    assert reader.current_policy_sha256("project.alpha", "snapshot.other") is None
    assert read_count == 2
    assert observation.settings is not None
    assert observation.settings.developer_policies == (policy,)


def test_provider_policy_reader_rejects_incoherent_equal_policy_observation(
    tmp_path: Path,
) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.alpha",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
        commands=(
            CommandSpec(
                command_id="test.run",
                executable=Path("/usr/bin/gnutrue"),
                arguments=(),
                working_directory=Path("/workspace"),
                timeout_seconds=5,
            ),
        ),
    )
    loader, observation, _ = _provider_policy_reader(tmp_path / "settings", policy)
    float_policy = DeveloperToolPolicy.from_policy_json(
        policy.policy_json.replace('"timeout_seconds":5,', '"timeout_seconds":5.0,')
    )
    assert float_policy == policy
    assert float_policy.sha256 != policy.sha256
    assert observation.settings is not None
    forged_settings = replace(observation.settings, developer_policies=(float_policy,))
    forged_observation = replace(observation, settings=forged_settings)
    reader = product_resources.ProductProviderRuntimePolicyGrantReader(loader, forged_observation)

    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        reader.current_policy_sha256("project.alpha", "snapshot.alpha")
    assert not current_policy_granted(reader, policy)


@pytest.mark.parametrize("change", ["mutation", "removal", "replacement", "symlink", "invalid"])
def test_provider_policy_reader_denies_changed_source_without_adoption(
    tmp_path: Path, change: str
) -> None:
    policy = DeveloperToolPolicy(
        project_id="project.alpha",
        snapshot_id="snapshot.alpha",
        files=WorkspaceFilePolicy(read_prefixes=("src",)),
    )
    root = tmp_path / "settings"
    loader, observation, reader = _provider_policy_reader(root, policy)
    path = root / "product-provider-runtime.json"
    payload = path.read_bytes()

    if change == "mutation":
        value = _provider_runtime_config()
        settings = cast(dict[str, object], value["settings"])
        settings["developer_policies"] = []
        _write_provider_runtime_config(root, value)
    elif change == "removal":
        path.unlink()
    elif change == "replacement":
        replacement = root / "replacement.json"
        replacement.write_bytes(payload)
        replacement.chmod(0o600)
        os.replace(replacement, path)
    elif change == "symlink":
        path.unlink()
        target = tmp_path / "provider-settings-target.json"
        target.write_bytes(payload)
        target.chmod(0o600)
        path.symlink_to(target)
    else:
        path.write_bytes(b"{")
        path.chmod(0o600)

    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        reader.current_policy_sha256("project.alpha", "snapshot.alpha")
    assert not current_policy_granted(reader, policy)
    assert observation.settings is not None
    assert observation.settings.developer_policies == (policy,)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.revalidate(observation)


@pytest.mark.parametrize(
    "payload",
    (
        '{"format":"agent-harness-product-provider-runtime-v1",'
        '"provider_id":"provider.codex","provider_id":"provider.codex","settings":{}}',
        json.dumps({**_provider_runtime_config(), "unknown": True}),
        json.dumps(
            {
                **_provider_runtime_config(),
                "settings": {
                    **cast(dict[str, object], _provider_runtime_config()["settings"]),
                    "scope": {
                        **cast(
                            dict[str, object],
                            cast(dict[str, object], _provider_runtime_config()["settings"])[
                                "scope"
                            ],
                        ),
                        "poll_interval": 60.001,
                    },
                },
            }
        ),
        json.dumps(
            {
                **_provider_runtime_config(),
                "settings": {
                    **cast(dict[str, object], _provider_runtime_config()["settings"]),
                    "client_limits": {
                        **cast(
                            dict[str, object],
                            cast(dict[str, object], _provider_runtime_config()["settings"])[
                                "client_limits"
                            ],
                        ),
                        "max_line_bytes": True,
                    },
                },
            }
        ),
        json.dumps(
            {
                **_provider_runtime_config(),
                "settings": {
                    **cast(dict[str, object], _provider_runtime_config()["settings"]),
                    "client_limits": {
                        **cast(
                            dict[str, object],
                            cast(dict[str, object], _provider_runtime_config()["settings"])[
                                "client_limits"
                            ],
                        ),
                        "max_line_bytes": 16777216,
                        "max_buffered_notifications": 4096,
                    },
                },
            }
        ),
    ),
)
def test_provider_runtime_loader_rejects_invalid_records(tmp_path: Path, payload: str) -> None:
    root = _valid_root(tmp_path)
    _write_provider_runtime_config(root, payload)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        product_resources.ProductProviderRuntimeConfigurationLoader(root).load()


def test_provider_runtime_loader_rejects_unsafe_file_metadata(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-provider-runtime.json"
    _write_provider_runtime_config(root)
    path.chmod(0o666)
    loader = product_resources.ProductProviderRuntimeConfigurationLoader(root)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.load()

    path.unlink()
    _write_provider_runtime_config(root)
    path.unlink()
    target = tmp_path / "provider-config-hardlink"
    target.write_bytes(json.dumps(_provider_runtime_config()).encode())
    target.chmod(0o600)
    os.link(target, path)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.load()

    path.unlink()
    target = tmp_path / "provider-config-target"
    target.write_text(json.dumps(_provider_runtime_config()), encoding="ascii")
    target.chmod(0o600)
    path.symlink_to(target)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        loader.load()


def test_provider_runtime_loader_rejects_change_during_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path)
    path = root / "product-provider-runtime.json"
    _write_provider_runtime_config(root)
    original_read = os.read
    changed = False

    def replace_after_read(descriptor: int, count: int) -> bytes:
        nonlocal changed
        block = original_read(descriptor, count)
        if block and not changed:
            changed = True
            path.write_bytes(json.dumps(_provider_runtime_config(), separators=(",", ":")).encode())
            path.chmod(0o600)
        return block

    monkeypatch.setattr(os, "read", replace_after_read)
    with pytest.raises(product_resources.ProductProviderRuntimeConfigurationError):
        product_resources.ProductProviderRuntimeConfigurationLoader(root).load()


def test_provider_runtime_child_requires_digest_argument() -> None:
    parser = product_owner_process._parser()
    with pytest.raises(SystemExit) as error:
        parser.parse_args(
            [
                "--state-root",
                "/tmp/state",
                "--runtime-id",
                RUNTIME,
                "--start-command-id",
                "command.start",
                "--root-device",
                "1",
                "--root-inode",
                "2",
                "--manifest-device",
                "1",
                "--manifest-inode",
                "3",
                "--manifest-sha256",
                "a" * 64,
                "--control-device",
                "1",
                "--control-inode",
                "4",
                "--resource-digest",
                "b" * 64,
            ]
        )
    assert error.value.code == 2


def test_factory_does_not_initialize_replaced_empty_control_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path)
    control_path = root / "runtime-control.sqlite"

    def replace_before_open(
        path: Path,
        runtime_id: str,
        *,
        mode: str,
        existing_only: bool = False,
        timeout: float = 5.0,
    ) -> SQLiteRuntimeControlStore:
        path.unlink()
        path.write_bytes(b"")
        path.chmod(0o600)
        return SQLiteRuntimeControlStore(
            path, runtime_id, mode=mode, existing_only=existing_only, timeout=timeout
        )

    monkeypatch.setattr(product_resources, "SQLiteRuntimeControlStore", replace_before_open)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert control_path.read_bytes() == b""


def test_shared_repository_projects_get_distinct_workspace_roots_and_branches(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    records = [manager.create("task.shared") for manager in resources.workspace_managers]
    assert records[0].workspace_path != records[1].workspace_path
    assert records[0].branch != records[1].branch
    assert records[0].branch == "harness/{}/{}".format(
        hashlib.sha256(b"project.alpha").hexdigest(), hashlib.sha256(b"task.shared").hexdigest()
    )
    assert records[1].branch == "harness/{}/{}".format(
        hashlib.sha256(b"project.beta").hexdigest(), hashlib.sha256(b"task.shared").hexdigest()
    )


@pytest.mark.parametrize(
    ("control_mode", "invocation_version"),
    [("FIXTURE_DISPATCH", 2), ("PRODUCT_DISPATCH", 1)],
)
def test_existing_factory_refuses_wrong_control_mode_or_invocation_v1_without_mutation(
    tmp_path: Path, control_mode: str, invocation_version: int
) -> None:
    root = _valid_root(tmp_path, control_mode=control_mode, invocation_version=invocation_version)
    before = _file_hashes(root)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before


def test_existing_factory_refuses_control_runtime_mismatch_without_mutation(tmp_path: Path) -> None:
    root = _valid_root(tmp_path, control_runtime_id="runtime.other")
    before = _file_hashes(root)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before


@pytest.mark.parametrize("target", ["missing", "symlink", "wrong-format", "task-v1"])
def test_existing_factory_refuses_invalid_store_preflight_without_mutation(
    tmp_path: Path, target: str
) -> None:
    root = _valid_root(tmp_path)
    victim = root / ("artifacts.sqlite" if target in {"missing", "symlink"} else "tasks.sqlite")
    if target == "missing":
        victim.unlink()
    elif target == "symlink":
        victim.unlink()
        victim.symlink_to(root / "execution.sqlite")
    else:
        import sqlite3

        with sqlite3.connect(victim) as connection:
            if target == "wrong-format":
                connection.execute("PRAGMA application_id=0")
            else:
                connection.execute("PRAGMA user_version=1")
    before = _file_hashes(root)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before


def test_existing_factory_refuses_database_inode_aliases_without_mutation(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    alias = root / "artifacts.sqlite"
    alias.unlink()
    os.link(root / "execution.sqlite", alias)
    before = _file_hashes(root)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before


def test_existing_factory_refuses_unsafe_sqlite_companion(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    target = root / "execution.sqlite"
    (root / "configuration.sqlite-wal").symlink_to(target)
    before = _file_hashes(root)
    with pytest.raises(ProductResourceStoreError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before


@pytest.mark.parametrize(
    "directory_name",
    ["runner-locks", "runner-quota-waits", "runner-quota-observation-retries", "projects"],
)
def test_existing_factory_refuses_external_directory_symlinks_before_writes(
    tmp_path: Path, directory_name: str
) -> None:
    root = _valid_root(tmp_path)
    external = tmp_path / "external"
    external.mkdir(mode=0o700)
    victim = root / directory_name
    shutil.rmtree(victim)
    victim.symlink_to(external, target_is_directory=True)
    before = _file_hashes(root)
    with pytest.raises(ProductResourcePathError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before
    assert list(external.iterdir()) == []


def test_existing_factory_refuses_external_project_namespace_symlink_before_writes(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    projects = root / "projects"
    external = tmp_path / "external-project"
    external.mkdir(mode=0o700)
    project_root = projects / hashlib.sha256(b"project.alpha").hexdigest()
    shutil.rmtree(project_root)
    project_root.symlink_to(external, target_is_directory=True)
    before = _file_hashes(root)
    with pytest.raises(ProductResourcePathError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before
    assert list(external.iterdir()) == []


@pytest.mark.parametrize(
    ("projects", "role_id"),
    [(("project.alpha",), "role.missing"), (("project.missing",), ROLE)],
)
def test_invalid_project_or_role_is_rejected_before_workspace_directories(
    tmp_path: Path, projects: tuple[str, ...], role_id: str
) -> None:
    root = _valid_root(tmp_path)
    _manifest(root, projects=projects, role_id=role_id)
    before = _file_hashes(root)
    expected_error = (
        ProductResourceBindingError if role_id == "role.missing" else ProductResourcePathError
    )
    with pytest.raises(expected_error):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert _file_hashes(root) == before


def test_handle_validation_detects_database_inode_replacement(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    original = root / "configuration.sqlite"
    replacement = root / "configuration.replacement"
    replacement.write_bytes(original.read_bytes())
    replacement.chmod(0o600)
    os.replace(replacement, original)
    with pytest.raises(ProductResourceStoreError):
        resources.validate()


def test_handle_validation_detects_state_root_replacement(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    replacement = tmp_path / "replacement"
    shutil.copytree(root, replacement)
    old_root = tmp_path / "old-state"
    os.replace(root, old_root)
    os.replace(replacement, root)
    with pytest.raises(ProductResourcePathError):
        resources.validate()


@pytest.mark.parametrize(
    "directory_name",
    ["runner-locks", "runner-quota-waits", "runner-quota-observation-retries", "projects"],
)
def test_handle_validation_detects_resource_directory_replacement(
    tmp_path: Path, directory_name: str
) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    directory = root / directory_name
    moved = root / f"{directory_name}.old"
    os.replace(directory, moved)
    directory.mkdir(mode=0o700)
    with pytest.raises(ProductResourcePathError):
        resources.validate()


def test_handle_validation_detects_project_workspace_root_replacement(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    project_root = resources.paths.project_workspace_root("project.alpha")
    moved = project_root.with_name("project.alpha.old")
    os.replace(project_root, moved)
    project_root.mkdir(mode=0o700)
    with pytest.raises(ProductResourcePathError):
        resources.validate()


def test_handle_validation_detects_directory_permission_drift(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    resources.paths.runner_quota_waits.chmod(0o750)
    with pytest.raises(ProductResourcePathError):
        resources.validate()


@pytest.mark.asyncio
async def test_runner_refuses_missing_snapshot_pin_before_workspace_creation(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    runner = cast(ProductRunner, resources.bindings[0].runner)
    with pytest.raises(RunnerRefused):
        await runner.submit(
            task_id="task.invalid-snapshot",
            goal="Implement a bounded feature",
            acceptance_criteria=("The feature is complete",),
            snapshot_id="snapshot.missing",
        )
    assert not (resources.workspace_managers[0]._workspaces / "task.invalid-snapshot").exists()


def _apply_control(control: SQLiteRuntimeControlStore, operation: RuntimeControlOperation) -> None:
    if (
        isinstance(operation, RegisterCommand)
        and operation.command.operation == "START"
        and operation.command.execution_basis is None
        and control.mode == "PRODUCT_DISPATCH"
    ):
        operation = operation.model_copy(
            update={
                "command": operation.command.model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
            }
        )
    head = control.get_head()
    if isinstance(operation, ClaimStart) and operation.resource_digest is None:
        operation = operation.model_copy(update={"resource_digest": _TEST_RESOURCE_DIGEST})
    control.apply(
        RuntimeControlWriteRequest(
            write_id=f"write.{os.urandom(16).hex()}",
            runtime_id=RUNTIME,
            expected_revision=head.revision,
            operation=operation,
        )
    )


def _register_stop(control: SQLiteRuntimeControlStore, command_id: str = "command.stop") -> None:
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(control, RegisterCommand(command=command))


def _launch_binding_arguments(binding: ProductRuntimeLaunchBinding) -> list[str]:
    if binding.execution_basis is None:
        raise AssertionError("child launch binding has no execution basis")
    return [
        "--root-device",
        str(binding.root_device),
        "--root-inode",
        str(binding.root_inode),
        "--manifest-device",
        str(binding.manifest_device),
        "--manifest-inode",
        str(binding.manifest_inode),
        "--manifest-sha256",
        binding.manifest_sha256,
        "--control-device",
        str(binding.control_device),
        "--control-inode",
        str(binding.control_inode),
        "--resource-digest",
        binding.resource_digest,
        "--provider-runtime-digest",
        binding.provider_runtime_digest,
        "--execution-basis",
        binding.execution_basis,
    ]


def _start_product_runtime(
    state_root: Path,
    runtime_id: str,
    command_id: str,
    *,
    process_boundary: ProcessBoundary | None = None,
    provider_runtime_digest: str = "ABSENT",
) -> ProductRuntimeGeneration:
    root_stat = state_root.stat()
    manifest = state_root / "product-runtime.json"
    manifest_stat = manifest.stat()
    control = state_root / "runtime-control.sqlite"
    control_stat = control.stat()
    paths = product_resources.derive_product_runtime_paths(state_root)
    manifest_value = json.loads(manifest.read_text(encoding="utf-8"))
    project_ids = tuple(item["project_id"] for item in manifest_value["projects"])
    database_paths = {
        "runtime-control.sqlite": paths.runtime_control,
        "configuration.sqlite": paths.configuration,
        "product-catalog.sqlite": paths.product_catalog,
        "tasks.sqlite": paths.tasks,
        "execution.sqlite": paths.execution,
        "invocations.sqlite": paths.invocations,
        "artifacts.sqlite": paths.artifacts,
        "product-submissions.sqlite": paths.product_submissions,
        "product-task-resumes.sqlite": paths.product_task_resumes,
        "product-task-cancellations.sqlite": paths.product_task_cancellations,
    }
    directory_identities = product_resources._check_resource_directories(
        paths, project_ids, allow_missing=False
    )
    try:
        owner_lock = (state_root / "runtime-owner.lock").stat()
        fixed_digest = product_runtime_resource_digest(
            runtime_id=manifest_value["runtime_id"],
            project_ids=project_ids,
            root_identity=(root_stat.st_dev, root_stat.st_ino),
            manifest_identity=(
                manifest_stat.st_dev,
                manifest_stat.st_ino,
                hashlib.sha256(manifest.read_bytes()).hexdigest(),
            ),
            database_identities={
                name: (path.stat().st_dev, path.stat().st_ino)
                for name, path in database_paths.items()
            },
            owner_lock_identity=(
                owner_lock.st_dev,
                owner_lock.st_ino,
                owner_lock.st_uid,
                stat.S_IMODE(owner_lock.st_mode),
            ),
            directory_identities=directory_identities,
        )
    except OSError:
        fixed_digest = "0" * 64
    binding = ProductRuntimeLaunchBinding(
        root_device=root_stat.st_dev,
        root_inode=root_stat.st_ino,
        manifest_device=manifest_stat.st_dev,
        manifest_inode=manifest_stat.st_ino,
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        control_device=control_stat.st_dev,
        control_inode=control_stat.st_ino,
        resource_digest=fixed_digest,
        provider_runtime_digest=provider_runtime_digest,
        execution_basis="FIXED_FAKE_V1",
    )
    return start_product_runtime(
        state_root,
        runtime_id,
        command_id,
        expected_launch_binding=binding,
        process_boundary=process_boundary,
    )


def _startup_root(
    tmp_path: Path,
    *,
    command_id: str = "command.startup",
    target_generation: int = 0,
    execution_basis: RuntimeExecutionBasis | None = None,
) -> tuple[Path, RuntimeCommand]:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=target_generation,
        requested_at=now,
        deadline=now + timedelta(hours=1),
        execution_basis=execution_basis,
    )
    if execution_basis == "CODEX_PROCESS_BOUND_V1":
        control = SQLiteRuntimeControlStore(
            root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
        )
        _apply_control(control, RegisterCommand(command=command))
    else:
        ProductRuntimeCommandService(root, RUNTIME).register(command)
    return root, command


def _process_bound_start_inputs(
    tmp_path: Path, *, selected: bool = True, command_id: str = "command.start.codex"
) -> tuple[Path, RuntimeCommand, str, ProductRuntimeLaunchBinding]:
    root, command = _startup_root(
        tmp_path, command_id=command_id, execution_basis="CODEX_PROCESS_BOUND_V1"
    )
    support_binary = tmp_path / "fake-owner-executable"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    codex_binary = tmp_path / "offline-fake-codex"
    prepare_fake_app_server(codex_binary)
    digest, _profiles_root = _configure_codex_capsule(
        root,
        selected=selected,
        codex_binary=str(codex_binary),
        support_binary=str(support_binary),
    )
    service = ProductRuntimeCommandService(root, RUNTIME)
    binding = service.pin_launch_binding(start_command_id=command_id)
    assert binding.execution_basis == "CODEX_PROCESS_BOUND_V1"
    return root, command, digest, binding


def _configure_codex_capsule(
    root: Path,
    *,
    selected: bool = True,
    role_id: str = ROLE,
    codex_binary: str | None = None,
    support_binary: str | None = None,
    systemd_run_binary: str | None = None,
    systemctl_binary: str | None = None,
    busctl_binary: str | None = None,
    env_binary: str | None = None,
    runtime_directory: str | None = None,
    cgroup_root_path: str | None = None,
    client_limits: dict[str, object] | None = None,
) -> tuple[str, Path]:
    profiles_root = root.parent / "codex-profiles"
    profiles_root.mkdir(mode=0o700)
    profile_root = profiles_root / "profile.codex"
    profile_root.mkdir(mode=0o700)
    (profile_root / "codex").mkdir(mode=0o700)
    (profile_root / "home").mkdir(mode=0o700)
    (profile_root / "profile.lock").touch(mode=0o600)
    (profile_root / "profile.lock").chmod(0o600)
    runtime_dir = (
        Path(runtime_directory) if runtime_directory is not None else root.parent / "runtime-dir"
    )
    if runtime_directory is None:
        runtime_dir.mkdir(mode=0o700)
    cgroup_root = (
        Path(cgroup_root_path) if cgroup_root_path is not None else root.parent / "cgroup-root"
    )
    if cgroup_root_path is None:
        cgroup_root.mkdir(mode=0o700)
    value = _provider_runtime_config()
    settings = cast(dict[str, object], value["settings"])
    settings["profiles_root"] = str(profiles_root)
    if support_binary is None:
        executable_path = root.parent / "fake-codex-support-executable"
        shutil.copyfile(Path(sys.executable).resolve(), executable_path)
        executable_path.chmod(0o755)
        support_binary = str(executable_path)
    executable = support_binary
    settings["codex_binary"] = codex_binary or executable
    if client_limits is not None:
        cast(dict[str, object], settings["client_limits"]).update(client_limits)
    settings["busctl_binary"] = busctl_binary or executable
    scope = cast(dict[str, object], settings["scope"])
    scope.update(
        systemd_run=systemd_run_binary or executable,
        systemctl=systemctl_binary or executable,
        env_binary=env_binary or executable,
        runtime_dir=str(runtime_dir),
        cgroup_root=str(cgroup_root),
    )
    digest = _write_provider_runtime_config(root, value)
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    catalog.put_profile(
        CatalogProfile(
            settings_revision=1,
            profile=AccountProfile(
                profile_id="profile.codex",
                revision=1,
                name="Codex test profile",
                provider_id="provider.codex",
            ),
            profiles_root_ref=str(profiles_root),
            enabled=True,
        ),
        None,
    )
    catalog.put_agent(
        CatalogAgent(
            agent=AgentDefinition(
                agent_id="agent.codex",
                revision=1,
                name="Codex test agent",
                role_id=role_id,
                role_revision=1,
                provider_id="provider.codex",
                profile_id="profile.codex",
            ),
            status="PRODUCT",
        ),
        None,
    )
    if selected:
        configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
        for project_id in PROJECTS:
            previous = configuration.get_latest_project(project_id)
            assert previous is not None
            configuration.save_project_revision(
                previous.model_copy(
                    update={
                        "config_revision": previous.config_revision + 1,
                        "enabled_agent_ids": ("agent.fake", "agent.codex"),
                    }
                ),
                previous.config_revision,
            )
    return digest, profiles_root


def _process_bound_generation_inputs(
    root: Path,
    *,
    role_id: str = ROLE,
    codex_binary: str | None = None,
    support_binary: str | None = None,
    client_limits: dict[str, object] | None = None,
) -> tuple[
    ProductRuntimeResources,
    LocalOwnerLock,
    RuntimeOwnerIdentity,
    ProductOwnerOperationPinSet,
    ProcessBoundaryContext,
]:
    if codex_binary is None:
        codex_binary_path = root.parent / "offline-fake-codex"
        prepare_fake_app_server(codex_binary_path)
        codex_binary = str(codex_binary_path)
    provider_digest, _profiles_root = _configure_codex_capsule(
        root,
        role_id=role_id,
        codex_binary=codex_binary,
        support_binary=support_binary,
        client_limits=client_limits,
    )
    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    owner_lock = LocalOwnerLock(root).acquire()
    identity = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=1, owner_token="d" * 64)
    capsule_digest = resources.capture_provider_recovery_capsule(1)
    assert capsule_digest is not None
    capsule = load_recovery_capsule(
        resources.invocations, RUNTIME, 1, expected_sha256=capsule_digest
    )
    assert isinstance(capsule, RecoveryCapsuleV2)
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id="command.start.private-test-composition",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
        execution_basis="CODEX_PROCESS_BOUND_V1",
    )
    _apply_control(resources.control, RegisterCommand(command=command))
    lock_stat = (root / "runtime-owner.lock").stat()
    lock_identity = (
        lock_stat.st_dev,
        lock_stat.st_ino,
        lock_stat.st_uid,
        stat.S_IMODE(lock_stat.st_mode),
    )
    resource_digest = resources.fixed_resource_digest(lock_identity)
    _apply_control(
        resources.control,
        ClaimStart(
            command_id=command.command_id,
            owner_identity=identity,
            process_identity=read_current_process_identity(),
            resource_digest=resource_digest,
            provider_recovery_capsule_digest=capsule_digest,
            execution_basis="CODEX_PROCESS_BOUND_V1",
        ),
    )
    _apply_control(
        resources.control,
        Ready(command_id=command.command_id, owner_identity=identity),
    )
    manager_root = (
        f"/user.slice/user-{capsule.runtime_uid}.slice/user@{capsule.runtime_uid}.service"
    )
    typed = SimpleNamespace(
        manager_control_group_root=manager_root,
        manager_control_group_root_identity=_manager_root_identity(capsule, manager_root),
    )
    manager_identity = _manager_snapshot(typed, capsule, now)
    settings_digest = resources.provider_runtime_observation.digest
    assert settings_digest is not None
    pins = ProductOwnerOperationPinSet(
        tuple(
            (
                project_id,
                profile_id,
                ProductOwnerOperationPins(
                    owner_identity=identity,
                    owner_process=read_current_process_identity(),
                    execution_basis="CODEX_PROCESS_BOUND_V1",
                    resource_digest=resource_digest,
                    provider_id="provider.codex",
                    profile_id=profile_id,
                    settings_digest=settings_digest,
                    capsule=capsule,
                    capsule_digest=capsule_digest,
                    manager_anchor_identity=manager_identity,
                ),
            )
            for project_id, profile_id in capsule.project_profiles
        )
    )
    context = ProcessBoundaryContext(
        runtime_id=RUNTIME,
        owner_generation=1,
        capsule_digest=capsule_digest,
    )
    return resources, owner_lock, identity, pins, context


def test_startup_claims_exact_pending_command_and_returns_locked_generation(
    tmp_path: Path,
) -> None:
    root, command = _startup_root(tmp_path)
    other = RuntimeCommand(
        command_id="command.start.unselected",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=command.requested_at,
        deadline=command.deadline,
    )
    ProductRuntimeCommandService(root, RUNTIME).register(other)
    generation = _start_product_runtime(root, RUNTIME, command.command_id)
    try:
        head = generation.resources.control.get_head()
        record = generation.resources.control.get_command(command.command_id)
        assert head.last_generation == 1
        assert head.owner is not None
        assert head.owner.state == "RUNNING"
        assert head.owner.identity == generation.owner_identity
        assert head.owner.execution_basis == "FIXED_FAKE_V1"
        assert record is not None and record.outcome == "SUCCEEDED"
        assert record.command == command.model_copy(update={"execution_basis": "FIXED_FAKE_V1"})
        unselected = generation.resources.control.get_command(other.command_id)
        assert unselected is not None and unselected.outcome == "PENDING"
        assert generation.handoff is not None
        bound_runners = [cast(ProductRunner, binding.runner) for binding in generation.bindings]
        assert all(runner._dispatch_handoff is generation.handoff for runner in bound_runners)
        assert all(runner._owner_operation_coordinator is None for runner in bound_runners)
        assert not hasattr(generation, "owner_lock")
        assert not hasattr(generation, "close")
        contender = LocalOwnerLock(root, existing_only=True)
        with pytest.raises(LocalOwnerLockContended):
            contender.acquire()
        assert head.owner.provider_recovery_capsule_digest is None
    finally:
        generation._owner_lock.close()


def test_process_bound_start_composes_after_ready_and_retains_owner_lock(
    tmp_path: Path,
) -> None:
    root, command, digest, binding = _process_bound_start_inputs(tmp_path)
    generation = start_product_runtime(
        root,
        RUNTIME,
        command.command_id,
        expected_launch_binding=binding,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        head = generation.resources.control.get_head()
        record = generation.resources.control.get_command(command.command_id)
        assert head.owner is not None
        assert head.owner.state == "RUNNING"
        assert head.owner.execution_basis == "CODEX_PROCESS_BOUND_V1"
        assert head.owner.provider_recovery_capsule_digest is not None
        assert record is not None and record.outcome == "SUCCEEDED"
        assert generation._owner_composition is not None
        assert generation._owner_composition.runner_composition is not None
        assert generation._owner_operation_coordinator is not None
        assert all(
            cast(ProductRunner, binding.runner)._owner_operation_coordinator
            is generation._owner_operation_coordinator
            for binding in generation.bindings
        )
        contender = LocalOwnerLock(root, existing_only=True)
        with pytest.raises(LocalOwnerLockContended):
            contender.acquire()
    finally:
        generation._owner_lock.close()


def test_process_bound_abandoned_recovery_validates_pending_start_and_fake_binary_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, command, _digest, first_binding = _process_bound_start_inputs(
        tmp_path, command_id="command.start.before-recovery"
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    next_command = RuntimeCommand(
        command_id="command.start.next-generation",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(hours=1),
        execution_basis="CODEX_PROCESS_BOUND_V1",
    )
    _apply_control(control, RegisterCommand(command=next_command))
    generation = start_product_runtime(
        root,
        RUNTIME,
        command.command_id,
        expected_launch_binding=first_binding,
        _offline_composition=ProductOfflineComposition(),
    )
    generation._owner_lock.close()
    before = control.get_head()
    recovery_calls: list[bool] = []

    def unexpected_recovery(*_args: object, **_kwargs: object) -> object:
        recovery_calls.append(True)
        raise AssertionError("abandoned recovery began before preflight passed")

    monkeypatch.setattr(
        product_startup, "recover_abandoned_product_generation", unexpected_recovery
    )
    next_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding(
        start_command_id=next_command.command_id
    )
    with pytest.raises(ProductRuntimeStartupError) as missing_composition:
        start_product_runtime(
            root,
            RUNTIME,
            next_command.command_id,
            expected_launch_binding=next_binding,
        )
    assert "requires its exact private composition" in str(missing_composition.value.__cause__)
    assert control.get_head() == before
    assert recovery_calls == []

    with pytest.raises(ProductRuntimeStartupError) as missing_start:
        start_product_runtime(
            root,
            RUNTIME,
            "command.start.missing",
            expected_launch_binding=next_binding,
            _offline_composition=ProductOfflineComposition(),
        )
    assert "START command is not pending" in str(missing_start.value.__cause__)
    assert control.get_head() == before
    assert recovery_calls == []

    executable = tmp_path / "offline-fake-codex"
    original = executable.read_bytes()
    executable.write_bytes(original + b"changed\n")
    try:
        with pytest.raises(ProductRuntimeStartupError) as changed_binary:
            start_product_runtime(
                root,
                RUNTIME,
                next_command.command_id,
                expected_launch_binding=next_binding,
                _offline_composition=ProductOfflineComposition(),
            )
        assert control.get_head() == before
        assert recovery_calls == []
        pending = control.get_command(next_command.command_id)
        assert pending is not None and pending.outcome == "PENDING"
        cause = changed_binary.value.__cause__
        assert isinstance(cause, ProductRuntimeStartupError)
        assert "composition pins" in str(cause)
    finally:
        executable.write_bytes(original)


def test_process_bound_start_without_private_manager_injection_refuses_before_claim(
    tmp_path: Path,
) -> None:
    root, command, _digest, binding = _process_bound_start_inputs(
        tmp_path, command_id="command.start.codex-no-private-injection"
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError, match="bootstrap failed") as error:
        start_product_runtime(
            root,
            RUNTIME,
            command.command_id,
            expected_launch_binding=binding,
        )
    assert isinstance(error.value.__cause__, ProductRuntimeStartupError)
    assert "requires its exact private composition" in str(error.value.__cause__)
    assert control.get_head() == before
    record = control.get_command(command.command_id)
    assert record is not None and record.outcome == "PENDING"


@pytest.mark.parametrize(
    ("selected", "change_pair"), [(False, False), (True, True)], ids=["missing", "changed-pair"]
)
def test_process_bound_start_refuses_invalid_project_profile_membership_before_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    selected: bool,
    change_pair: bool,
) -> None:
    root, command, _digest, binding = _process_bound_start_inputs(
        tmp_path,
        selected=selected,
        command_id=(
            "command.start.codex-pair-change" if change_pair else "command.start.codex-empty"
        ),
    )
    original_capture = ProductRuntimeResources.capture_provider_recovery_capsule
    capture_calls = 0

    def capture_then_change_pair(resources: ProductRuntimeResources, generation: int) -> str | None:
        nonlocal capture_calls
        result = original_capture(resources, generation)
        capture_calls += 1
        if change_pair and capture_calls == 1:
            project = resources.configuration.get_latest_project("project.alpha")
            assert project is not None
            resources.configuration.save_project_revision(
                project.model_copy(update={"enabled_agent_ids": ("agent.fake",)}),
                project.config_revision,
            )
        return result

    if change_pair:
        monkeypatch.setattr(
            ProductRuntimeResources, "capture_provider_recovery_capsule", capture_then_change_pair
        )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        start_product_runtime(
            root,
            RUNTIME,
            command.command_id,
            expected_launch_binding=binding,
            _offline_composition=ProductOfflineComposition(),
        )
    assert capture_calls == (1 if change_pair else 0)
    assert control.get_head() == before
    record = control.get_command(command.command_id)
    assert record is not None and record.outcome == "PENDING"


def test_process_bound_composition_failure_recovers_and_releases_child_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, command, digest, binding = _process_bound_start_inputs(
        tmp_path, command_id="command.start.codex-compose-failure"
    )

    @contextlib.asynccontextmanager
    async def unavailable_manager(_capsule: RecoveryCapsuleV2) -> Any:
        raise RuntimeError("injected fake manager observation failure")
        yield cast(Any, None)

    monkeypatch.setattr(ProductOfflineComposition, "capture_manager", unavailable_manager)
    with pytest.raises(ProductRuntimeStartupError):
        start_product_runtime(
            root,
            RUNTIME,
            command.command_id,
            expected_launch_binding=binding,
            _offline_composition=ProductOfflineComposition(),
        )

    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    head = control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    contender = LocalOwnerLock(root, existing_only=True).acquire()
    contender.close()
    reopened = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=digest
    ).open_existing()
    reopened.validate()


@pytest.mark.asyncio
async def test_private_test_composition_is_shared_and_cannot_prove_cleanup(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, boundary_context = _process_bound_generation_inputs(root)
    handler_calls: list[str] = []

    async def launch_handler(_request: Any, _lock: ProfileLock) -> OwnerOperationLaunchEvidence:
        handler_calls.append("launch")
        raise AssertionError("fake launch handler must not be called")

    async def resolution_handler(
        request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        handler_calls.append("resolution")
        return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    async def positive_test_boundary(
        request: ProcessBoundaryRequest,
    ) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="process.use.test-positive",
            unit_name="codex-profile-test.scope",
            empty=True,
        )

    composition = _ProductRuntimeTestComposition(
        pins=pins,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
        process_boundary_v2=positive_test_boundary,
        process_boundary_context=boundary_context,
    )
    generation = ProductRuntimeGeneration(
        resources,
        owner_lock,
        identity,
        _test_composition=composition,
    )
    try:
        runners = [cast(ProductRunner, binding.runner) for binding in generation.bindings]
        coordinator = generation._owner_operation_coordinator
        assert coordinator is not None
        assert coordinator._pins is pins
        assert coordinator._generation_source is generation._operation_source
        assert len(runners) == len(resources.bindings) == 2
        assert all(runner._owner_operation_coordinator is coordinator for runner in runners)
        assert all(runner._process_use_gate is generation.process_use_gate for runner in runners)
        assert all(runner._dispatch_handoff is generation.handoff for runner in runners)
        assert runners[0]._adapter_factory is runners[1]._adapter_factory
        assert runners[0]._observer is runners[1]._observer
        assert all(
            runner._settings.non_provider_errors == (CodexNonProviderError,) for runner in runners
        )
        assert all(runner._settings.max_unverified_failure_retries == 1 for runner in runners)
        assert all(runner._boundary is None for runner in runners)
        with pytest.raises(ProductOwnerOperationError, match="omits"):
            ProductOwnerOperationPinSet(pins.entries[:-1])

        first_project, first_profile = pins.entries[0][:2]
        boundary_request = ProcessBoundaryRequest(
            context=boundary_context,
            provider_id="provider.codex",
            profile_id=first_profile,
            invocation_key=ProviderInvocationKey(
                scope=RunScope(
                    project_id=first_project,
                    task_id="task.private-boundary",
                    run_id="run.private-boundary",
                ),
                attempt_id="attempt.private-boundary",
                request_id="request.private-boundary",
            ),
        )
        resolver = runners[0]._boundary_v2
        assert resolver is not None
        proof = await resolver(boundary_request)
        assert proof.request == boundary_request
        assert not proof.empty

        lease = await generation.process_use_gate.acquire(generation.generation)
        assert lease is not None
        selected_pins = pins.resolve(first_project, first_profile)
        task_key = TaskKey(project_id=first_project, task_id="task.fake-resolved")
        operation = QuotaOwnerOperation(
            task_key=task_key,
            observation_id="quota.observation.fake-resolved",
            profile_id=first_profile,
        )
        profile_lock = acquire_profile_lock_only(
            Path(selected_pins.capsule.profiles_root.path), first_profile
        )
        assert isinstance(profile_lock, ProfileLock)
        try:
            with runners[0]._lock(task_key) as task_lock:
                owner_task = asyncio.current_task()
                assert owner_task is not None
                binding = _OwnerOperationBinding(
                    owner_task=owner_task,
                    task_key=task_key,
                    task_lock=task_lock,
                    lease=lease,
                    generation=generation.generation,
                    pins=selected_pins,
                    kind="QUOTA",
                    operation=operation,
                    profile_lock=profile_lock,
                )
                coordinator._active_binding = binding
                fake_reply = await resolution_handler(
                    ProcessUseResolutionRequest(
                        request_id="request.fake-resolved",
                        result_id="result.fake-resolved",
                        resolution="FINISH",
                    ),
                    object(),
                )
                assert coordinator._deliver_terminal_reply(binding, fake_reply) is None
                assert binding.unresolved
                assert binding.terminal_reply is None
                assert generation.process_use_gate._active_lease is lease
                assert profile_lock.held
                assert handler_calls == ["resolution"]
                task_lock.revalidate(task_key)
        finally:
            if profile_lock.held:
                profile_lock.release()
            if generation.process_use_gate._active_lease is lease:
                generation.process_use_gate.release(lease)
    finally:
        owner_lock.close()


@pytest.mark.asyncio
async def test_code_owned_process_bound_composition_uses_closed_prelaunch_anchor(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    support_binary = tmp_path / "fake-owner-executable"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    resources, owner_lock, identity, fixture_pins, context = _process_bound_generation_inputs(
        root, support_binary=str(support_binary)
    )
    expected_pins = fixture_pins.entries[0][2]
    generation = await ProductRuntimeGeneration._prepare_process_bound_owner(
        resources,
        owner_lock,
        identity,
        _offline_composition=ProductOfflineComposition(),
    )
    try:
        assert generation._owner_composition is not None
        composition = generation._owner_composition
        assert type(composition.offline_composition) is ProductOfflineComposition
        assert len(composition.pins.entries) == len(fixture_pins.entries)
        assert all(
            pins.manager_anchor_identity.manager_control_group.startswith("/user.slice/")
            for _project_id, _profile_id, pins in composition.pins.entries
        )
        assert composition.process_boundary_context == context
        assert len(composition.pins.entries) == len(expected_pins.capsule.project_profiles)
        assert generation._owner_operation_coordinator is not None
        assert generation._owner_operation_coordinator._pins is composition.pins
        assert (
            generation._owner_operation_coordinator._generation_source
            is generation._operation_source
        )
        runners = [cast(ProductRunner, binding.runner) for binding in generation.bindings]
        assert len(runners) == len(resources.bindings) == 2
        assert all(
            runner._owner_operation_coordinator is generation._owner_operation_coordinator
            for runner in runners
        )
        assert all(runner._adapter_factory is runners[0]._adapter_factory for runner in runners)
        assert all(runner._observer is runners[0]._observer for runner in runners)
        assert all(runner._settings.max_unverified_failure_retries == 1 for runner in runners)
        assert all(
            runner._settings.non_provider_errors == (CodexNonProviderError,) for runner in runners
        )
        assert all(runner._boundary is None for runner in runners)
        resolver = runners[0]._boundary_v2
        assert resolver is not None
        project_id, profile_id = composition.pins.entries[0][:2]
        request = ProcessBoundaryRequest(
            context=context,
            provider_id="provider.codex",
            profile_id=profile_id,
            invocation_key=ProviderInvocationKey(
                scope=RunScope(
                    project_id=project_id,
                    task_id="task.owner-boundary-refusal",
                    run_id="run.owner-boundary-refusal",
                ),
                attempt_id="attempt.owner-boundary-refusal",
                request_id="request.owner-boundary-refusal",
            ),
        )
        with pytest.raises(
            ProductRuntimeGenerationError, match="requires accepted recovery evidence"
        ):
            await resolver(request)
        pin = composition.pins.resolve(project_id, profile_id)
        profile = next(item for item in pin.capsule.profiles if item.profile_id == profile_id)
        bad_launch = TaskProcessUseLaunchRequest(
            request_id="owner.request.bad-launch",
            runtime_id=identity.runtime_id,
            generation_id=str(identity.generation),
            capsule_digest=pin.capsule_digest,
            provider_id=pin.provider_id,
            profile_id=profile_id,
            settings_digest=pin.settings_digest,
            argv=(
                next(
                    item for item in pin.capsule.executables if item.name == "codex"
                ).identity.physical.path,
            ),
            environment={},
            cwd=profile.home.path,
            profile_lock=HeldProfileLockIdentity(
                profile_id=profile_id,
                device=profile.lock.device,
                inode=profile.lock.inode,
                uid=profile.lock.owner_uid,
                file_type=stat.S_IFREG,
                mode=profile.lock.mode,
                link_count=1,
            ),
            invocation_key=ProviderInvocationKey(
                scope=RunScope(
                    project_id=project_id,
                    task_id="task.owner-launch-refusal",
                    run_id="run.owner-launch-refusal",
                ),
                attempt_id="attempt.owner-launch-refusal",
                request_id="request.owner-launch-refusal",
            ),
            attempt_id="attempt.owner-launch-refusal",
            plan_digest="a" * 64,
        )
        with pytest.raises(ProductRuntimeGenerationError, match="launch inputs differ"):
            await composition.launch_handler(bad_launch, cast(ProfileLock, object()))

    finally:
        owner_lock.close()


@pytest.mark.asyncio
async def test_code_owned_process_bound_composition_rejects_wrong_manager_capsule(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    support_binary = tmp_path / "fake-owner-executable"
    shutil.copyfile(Path(sys.executable).resolve(), support_binary)
    support_binary.chmod(0o755)
    resources, owner_lock, identity, fixture_pins, _context = _process_bound_generation_inputs(
        root, support_binary=str(support_binary)
    )
    pins = fixture_pins.entries[0][2]
    snapshot = pins.manager_anchor_identity

    async def revalidate() -> ManagerAnchorSnapshot:
        return snapshot

    anchor = PinnedManagerAnchor(
        before=snapshot,
        _capsule_digest="0" * 64,
        _revalidator=revalidate,
        _held_fds=(),
    )

    @contextlib.asynccontextmanager
    async def manager_capture(capsule: RecoveryCapsuleV2) -> Any:
        try:
            yield PrelaunchManagerRoot(
                snapshot.manager_control_group,
                snapshot.manager_control_group_root_identity,
                anchor,
            )
        except BaseException:
            raise
        else:
            await anchor.revalidate()
        finally:
            anchor._close()

    try:
        with pytest.raises(
            ProductRuntimeGenerationError,
            match="complete private offline composition|manager capture alone",
        ):
            await ProductRuntimeGeneration._prepare_process_bound_owner(
                resources,
                owner_lock,
                identity,
                _manager_capture=manager_capture,
            )
    finally:
        owner_lock.close()


@pytest.mark.asyncio
async def test_generation_owner_coordinator_mediates_product_task_launch_and_resolution(
    tmp_path: Path,
) -> None:
    fixture_role_id = "role.codex.test-fixture"
    root = _valid_root(tmp_path, role_id=fixture_role_id)
    context = multiprocessing.get_context("fork")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(
        target=_run_private_generation_task_owner_child,
        args=(str(root), fixture_role_id, child),
    )
    process.start()
    child.close()
    try:
        assert parent.poll(15), "offline owner child did not report its Task evidence"
        result = parent.recv()
        process.join(timeout=5)
        assert not process.is_alive()
        assert result[0] == "ok", result
        assert result == ("ok", "unresolved", 1, 1)
        assert process.exitcode == 0
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)


def _run_private_generation_task_owner_child(
    root: str,
    fixture_role_id: str,
    connection: Any,
) -> None:
    try:
        asyncio.run(
            _exercise_private_generation_task_owner_child(Path(root), fixture_role_id, connection)
        )
    except BaseException as error:
        connection.send(("error", type(error).__name__, traceback.format_exc()))
        connection.close()
        os._exit(1)


async def _exercise_private_generation_task_owner_child(
    root: Path,
    fixture_role_id: str,
    connection: Any,
) -> None:
    resources, owner_lock, identity, pins, boundary_context = _process_bound_generation_inputs(
        root, role_id=fixture_role_id
    )
    project_id, profile_id = pins.entries[0][:2]
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.codex",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.private-composition",
            revision=1,
            text="Offline private composition test.",
        ),
        snapshot_id="snapshot.private-composition-task",
        created_at=datetime.now(UTC),
    )

    streams = _owner_operation_streams()
    launch_requests: list[TaskProcessUseLaunchRequest] = []
    launch_locks: list[ProfileLock] = []
    resolution_requests: list[ProcessUseResolutionRequest] = []
    resolution_receipts: list[Any] = []
    boundary_requests: list[ProcessBoundaryRequest] = []

    async def launch_handler(
        request: TaskProcessUseLaunchRequest | QuotaProcessUseLaunchRequest,
        lock: ProfileLock,
    ) -> OwnerOperationLaunchEvidence:
        assert isinstance(request, TaskProcessUseLaunchRequest)
        launch_requests.append(request)
        launch_locks.append(lock)
        selected = pins.resolve(request.invocation_key.scope.project_id, request.profile_id)
        recorded_at = datetime.now(UTC)
        manager_root = (
            f"/user.slice/user-{selected.capsule.runtime_uid}.slice/"
            f"user@{selected.capsule.runtime_uid}.service"
        )
        typed_intent, parent_intent = build_process_use_intent_v2(
            selected.capsule,
            request.profile_id,
            manager_root,
            _manager_root_identity(selected.capsule, manager_root),
            invocation_key=request.invocation_key,
            intent_at=recorded_at,
        )
        assert type(typed_intent) is TaskAttemptProcessUseIntentV2
        resources.invocations.create_process_use_intent(parent_intent)
        observed = _observation_v2(typed_intent, selected.capsule)
        process_use_id = parent_intent.process_use_id
        observed_event = resources.invocations.append_process_use_event(
            ProviderProcessUseEventInput(
                process_use_id=process_use_id,
                sequence=1,
                event_kind="OBSERVED",
                event_payload=encode_observed_process_use_v2(
                    observed, parent_intent, typed_intent, selected.capsule
                ),
                recorded_at=recorded_at,
            )
        )
        process_use_record = resources.invocations.get_process_use(process_use_id)
        assert process_use_record is not None
        placement = ProcessUseLaunchPlacement(request.request_id, "result.one", streams)

        class UnsettledSupervisor:
            async def finish(self, *_args: Any, **_kwargs: Any) -> None:
                return None

            async def abort(self, *_args: Any, **_kwargs: Any) -> None:
                return None

        return OwnerOperationLaunchEvidence(
            placement=placement,
            supervisor=cast(OwnerScopeSupervisor, UnsettledSupervisor()),
            supervisor_request_id=placement.request_id,
            supervisor_result_id=placement.result_id,
            typed_intent=typed_intent,
            process_use_record=process_use_record,
            observed_event=observed_event,
            observed=observed,
            manager_anchor_identity=_manager_snapshot(typed_intent, selected.capsule, recorded_at),
        )

    async def resolution_handler(
        request: ProcessUseResolutionRequest, receipt: Any
    ) -> ProcessUseTerminalReply:
        resolution_requests.append(request)
        resolution_receipts.append(receipt)
        return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    async def positive_boundary(
        request: ProcessBoundaryRequest,
    ) -> ProcessBoundaryProofV2:
        boundary_requests.append(request)
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="process.use.private-task",
            unit_name="codex-profile-private-task.scope",
            empty=True,
        )

    composition = _ProductRuntimeTestComposition(
        pins=pins,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
        process_boundary_v2=positive_boundary,
        process_boundary_context=boundary_context,
    )
    generation = ProductRuntimeGeneration(
        resources,
        owner_lock,
        identity,
        _test_composition=composition,
    )
    runner = cast(
        ProductRunner,
        next(binding.runner for binding in generation.bindings if binding.project_id == project_id),
    )
    coordinator = generation._owner_operation_coordinator
    assert coordinator is not None
    assert coordinator._pins is pins

    async def available_quota(
        _profile_id: str,
        *,
        owner_process_use_port: Any,
        owner_process_use_observation_id: str,
    ) -> QuotaReading:
        assert owner_process_use_port is not None
        assert owner_process_use_observation_id.startswith("quota.observation.")
        return reading("AVAILABLE")

    runner._observer = cast(Any, available_quota)
    codex_factory = runner._adapter_factory
    adapters: list[Any] = []
    adapter_ready = asyncio.Event()

    class WaitingOwnerAdapter:
        def __init__(self, context: AdapterContext) -> None:
            self._context = context
            self._codex_adapter = codex_factory(context)
            assert self._codex_adapter.capabilities.provider.provider_id == "provider.codex"
            self.capabilities = self._codex_adapter.capabilities
            self.profile_lock: ProfileLock | None = None
            self.request: ProviderExecutionRequest | None = None
            self.attempt: AttemptRecord | None = None
            self.launch_request: TaskProcessUseLaunchRequest | None = None
            self.resolution_request: ProcessUseResolutionRequest | None = None
            self.join_receipt: Any | None = None
            self.retained_after_failed_resolution = asyncio.Event()
            adapters.append(self)
            adapter_ready.set()

        async def execute(
            self,
            request: ProviderExecutionRequest,
            _snapshot: Any,
            attempt: AttemptRecord,
            *,
            cancellation: asyncio.Event | None = None,
            authorizer: Any = None,
            actions: tuple[Any, ...] = (),
            action_journal: Any = None,
            session_binding_journal: Any = None,
            dispatch_handoff: Any = None,
        ) -> Any:
            del cancellation, authorizer, actions, action_journal
            del session_binding_journal, dispatch_handoff
            port = self._context.owner_process_use_port
            assert port is not None
            self.request = request
            self.attempt = attempt
            selected = pins.resolve(request.scope.project_id, request.profile_id)
            seed_eligible(Path(selected.capsule.profiles_root.path), request.profile_id)
            lock = acquire_profile_lock_only(
                Path(selected.capsule.profiles_root.path), request.profile_id
            )
            assert isinstance(lock, ProfileLock)
            self.profile_lock = lock
            lock_stat = os.fstat(lock.fd)
            plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
            codex_settings = cast(CodexAppServerAdapter, self._codex_adapter)._settings
            self.launch_request = TaskProcessUseLaunchRequest(
                request_id="owner.request.private-composition-task",
                runtime_id=selected.owner_identity.runtime_id,
                generation_id=str(selected.owner_identity.generation),
                capsule_digest=selected.capsule_digest,
                provider_id=selected.provider_id,
                profile_id=request.profile_id,
                settings_digest=selected.settings_digest,
                argv=(str(codex_settings.codex_binary), "app-server"),
                environment={"PATH": codex_settings.path},
                cwd=str(self._context.workspace_resolver(request.workspace_ref)),
                profile_lock=HeldProfileLockIdentity(
                    profile_id=request.profile_id,
                    device=lock_stat.st_dev,
                    inode=lock_stat.st_ino,
                    uid=lock_stat.st_uid,
                    file_type=stat.S_IFMT(lock_stat.st_mode),
                    mode=stat.S_IMODE(lock_stat.st_mode),
                    link_count=lock_stat.st_nlink,
                ),
                invocation_key=ProviderInvocationKey(
                    scope=request.scope,
                    attempt_id=attempt.attempt_id,
                    request_id=request.request_id,
                ),
                attempt_id=attempt.attempt_id,
                plan_digest=hashlib.sha256(plan.model_dump_json().encode("ascii")).hexdigest(),
            )
            try:
                placement = cast(
                    ProcessUseLaunchPlacement,
                    await port.request_launch(self.launch_request, lock_source=lock),
                )
                self.join_receipt = await _owner_operation_joined(placement.streams)
                self.resolution_request = ProcessUseResolutionRequest(
                    placement.request_id,
                    placement.result_id,
                    "ABORT",
                )
                await port.request_resolution(
                    self.resolution_request,
                    session_join=self.join_receipt,
                )
                raise AssertionError("nonempty test evidence unexpectedly resolved cleanup")
            except asyncio.CancelledError:
                self.retained_after_failed_resolution.set()
                raise
            except Exception:
                try:
                    await asyncio.Event().wait()
                finally:
                    if lock.held:
                        lock.release()

    runner._adapter_factory = lambda context: WaitingOwnerAdapter(context)
    key = await runner.submit(
        task_id="task.private-composition-owner",
        goal="Exercise one offline owner-mediated Task launch.",
        acceptance_criteria=("The typed launch and resolution stay owner-bound.",),
        snapshot_id="snapshot.private-composition-task",
    )
    visit = asyncio.create_task(runner.run(key), name="private-composition-owner-task")
    try:
        try:
            await asyncio.wait_for(adapter_ready.wait(), timeout=5)
        except TimeoutError:
            if visit.done():
                await visit
            raise AssertionError("runner did not create an adapter") from None
        try:
            await asyncio.wait_for(adapters[0].retained_after_failed_resolution.wait(), timeout=5)
        except TimeoutError:
            raise AssertionError(
                "owner coordinator did not retain the failed Task resolution"
            ) from None
        adapter = adapters[0]
        request = adapter.request
        attempt = adapter.attempt
        launch_request = adapter.launch_request
        resolution_request = adapter.resolution_request
        assert request is not None and attempt is not None
        assert launch_request is not None and resolution_request is not None
        assert len(launch_requests) == len(launch_locks) == len(resolution_requests) == 1
        assert request.scope.project_id == project_id
        assert request.profile_id == profile_id
        assert attempt.scope == request.scope
        assert attempt.attempt_id == launch_request.attempt_id
        assert launch_request.invocation_key == ProviderInvocationKey(
            scope=request.scope,
            attempt_id=attempt.attempt_id,
            request_id=request.request_id,
        )
        selected = pins.resolve(project_id, profile_id)
        settings = adapter._codex_adapter._settings
        assert launch_request.runtime_id == identity.runtime_id
        assert launch_request.generation_id == str(identity.generation)
        assert launch_request.capsule_digest == selected.capsule_digest
        assert launch_request.provider_id == selected.provider_id
        assert launch_request.profile_id == selected.profile_id
        assert launch_request.settings_digest == selected.settings_digest
        assert launch_request.argv == (str(settings.codex_binary), "app-server")
        assert dict(launch_request.environment) == {"PATH": settings.path}
        assert launch_request.cwd == str(adapter._context.workspace_resolver(request.workspace_ref))
        assert launch_request.profile_lock.inode == selected.capsule.profiles[0].lock.inode
        expected_plan = ProviderInvocationPlan(request=request, live_actions="PROVIDER_REQUESTED")
        assert (
            launch_request.plan_digest
            == hashlib.sha256(expected_plan.model_dump_json().encode("ascii")).hexdigest()
        )
        assert launch_requests[0] == launch_request
        assert launch_locks[0] is adapter.profile_lock
        assert resolution_requests[0] == resolution_request
        assert resolution_request.request_id == launch_request.request_id
        assert resolution_request.result_id == "result.one"
        assert resolution_request.resolution == "ABORT"
        assert resolution_receipts == [adapter.join_receipt]
        assert boundary_requests == []
        assert adapter.profile_lock is not None and adapter.profile_lock.held

        binding = coordinator._active_binding
        assert binding is not None and binding.unresolved
        assert binding.task_key == key
        assert binding.pins == pins.resolve(project_id, profile_id)
        assert binding.launch_request == launch_request
        assert binding.resolution_request == resolution_request
        assert binding.session_join is adapter.join_receipt
        assert binding.terminal_reply is None
        assert binding.profile_lock is adapter.profile_lock
        assert generation.process_use_gate._active_lease is binding.lease
        assert binding.lease._owner_task is visit
        with pytest.raises(RunnerBusy):
            await runner.run(key)
    finally:
        error = sys.exc_info()[1]
        if error is None:
            connection.send(("ok", "unresolved", len(launch_requests), len(resolution_requests)))
            connection.close()
            os._exit(0)
        connection.send(("error", type(error).__name__, traceback.format_exc()))
        connection.close()
        os._exit(1)


@pytest.mark.parametrize(
    "mismatch",
    [
        "resource",
        "settings",
        "context",
        "codex_settings",
        "codex_capsule",
        "codex_journal",
    ],
)
def test_private_test_composition_mismatch_refuses_before_runner_binding(
    tmp_path: Path,
    mismatch: str,
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, boundary_context = _process_bound_generation_inputs(root)
    with pytest.raises(ProductOwnerOperationError, match="process-bound basis"):
        replace(pins.entries[0][2], execution_basis=cast(Any, "FIXED_FAKE_V1"))
    handler_calls: list[str] = []

    async def launch_handler(_request: Any, _lock: ProfileLock) -> OwnerOperationLaunchEvidence:
        handler_calls.append("launch")
        raise AssertionError("mismatched composition reached launch handler")

    async def resolution_handler(
        request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        handler_calls.append("resolution")
        return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    async def boundary(request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="process.use.mismatch",
            unit_name="codex-profile-mismatch.scope",
            empty=False,
        )

    if mismatch in ("resource", "settings"):
        entries = tuple(
            (
                project_id,
                profile_id,
                (
                    replace(pins.resolve(project_id, profile_id), resource_digest="e" * 64)
                    if mismatch == "resource"
                    else replace(pins.resolve(project_id, profile_id), settings_digest="e" * 64)
                ),
            )
            for project_id, profile_id, _ in pins.entries
        )
        pins = ProductOwnerOperationPinSet(entries)
    if mismatch == "context":
        boundary_context = replace(boundary_context, capsule_digest="f" * 64)
    expected_settings = None
    if mismatch in ("codex_settings", "codex_capsule", "codex_journal"):
        provider = resources.provider_runtime_observation.settings
        assert provider is not None
        expected_settings = CodexRunnerSettings(
            codex_binary=(
                Path("/usr/bin/not-the-pinned-codex")
                if mismatch == "codex_settings"
                else provider.codex_binary
            ),
            profiles_root=provider.profiles_root,
            path=provider.path,
            scope=provider.scope,
            client_limits=provider.client_limits,
            process_use_capsule=(
                None if mismatch == "codex_capsule" else pins.entries[0][2].capsule
            ),
            process_use_journal=(
                None
                if mismatch == "codex_capsule"
                else cast(Any, object())
                if mismatch == "codex_journal"
                else resources.invocations
            ),
        )
    composition = _ProductRuntimeTestComposition(
        pins=pins,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
        process_boundary_v2=boundary,
        process_boundary_context=boundary_context,
        expected_codex_settings=expected_settings,
    )
    try:
        with pytest.raises(ProductRuntimeGenerationError):
            ProductRuntimeGeneration(
                resources,
                owner_lock,
                identity,
                _test_composition=composition,
            )
        assert handler_calls == []
    finally:
        owner_lock.close()


def test_generation_rejects_non_test_composition_before_runner_binding(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, _pins_value, _context = _process_bound_generation_inputs(root)
    try:
        with pytest.raises(ProductRuntimeGenerationError, match="private test composition"):
            ProductRuntimeGeneration(
                resources,
                owner_lock,
                identity,
                _test_composition=cast(Any, object()),
            )
    finally:
        owner_lock.close()


def test_private_test_composition_refuses_changed_capsule_physical_identity(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, context = _process_bound_generation_inputs(root)
    changed_lock = Path(pins.entries[0][2].capsule.profiles[0].lock.path)
    changed_lock.chmod(0o640)
    handler_calls: list[str] = []

    async def launch_handler(_request: Any, _lock: ProfileLock) -> OwnerOperationLaunchEvidence:
        handler_calls.append("launch")
        raise AssertionError("changed capsule identity reached launch handler")

    async def resolution_handler(
        request: ProcessUseResolutionRequest, _receipt: Any
    ) -> ProcessUseTerminalReply:
        handler_calls.append("resolution")
        return ProcessUseTerminalReply(request.request_id, request.result_id, "RESOLVED")

    async def boundary(request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
        return ProcessBoundaryProofV2(
            request=request,
            process_use_id="process.use.changed-identity",
            unit_name="codex-profile-changed-identity.scope",
            empty=False,
        )

    composition = _ProductRuntimeTestComposition(
        pins=pins,
        launch_handler=launch_handler,
        resolution_handler=resolution_handler,
        process_boundary_v2=boundary,
        process_boundary_context=context,
    )
    try:
        with pytest.raises(ProductRuntimeGenerationError):
            ProductRuntimeGeneration(
                resources,
                owner_lock,
                identity,
                _test_composition=composition,
            )
        assert handler_calls == []
    finally:
        owner_lock.close()


@pytest.mark.parametrize(
    "binding_change",
    [
        "missing_basis",
        "mismatched_basis",
        "mismatched_resource_digest",
        "mismatched_provider_digest",
    ],
)
def test_startup_binding_mismatch_refuses_before_claim(
    tmp_path: Path,
    binding_change: str,
) -> None:
    root, command = _startup_root(tmp_path)
    service = ProductRuntimeCommandService(root, RUNTIME)
    binding = service.pin_launch_binding(start_command_id=command.command_id)
    if binding_change == "missing_basis":
        invalid_binding = replace(binding, execution_basis=None)
    elif binding_change == "mismatched_basis":
        invalid_binding = replace(binding, execution_basis="CODEX_PROCESS_BOUND_V1")
    elif binding_change == "mismatched_resource_digest":
        invalid_binding = replace(binding, resource_digest="f" * 64)
    else:
        invalid_binding = replace(binding, provider_runtime_digest="f" * 64)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    before = control.get_head()

    with pytest.raises(ProductRuntimeStartupError):
        start_product_runtime(
            root,
            RUNTIME,
            command.command_id,
            expected_launch_binding=invalid_binding,
        )

    after = control.get_head()
    record = control.get_command(command.command_id)
    assert after.revision == before.revision
    assert after.owner is None
    assert after.start_command is None
    assert record is not None and record.outcome == "PENDING"


@pytest.mark.parametrize(
    "persisted_basis",
    [None, "CODEX_PROCESS_BOUND_V1"],
    ids=["absent", "mismatched"],
)
def test_child_refuses_unverified_durable_start_basis_before_claim(
    tmp_path: Path,
    persisted_basis: RuntimeExecutionBasis | None,
) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id="command.start.unverified-basis",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
        execution_basis=persisted_basis,
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    head = control.get_head()
    control.apply(
        RuntimeControlWriteRequest(
            write_id="write.register.unverified-basis",
            runtime_id=RUNTIME,
            expected_revision=head.revision,
            operation=RegisterCommand(command=command),
        )
    )
    before = control.get_head()
    record_before = control.get_command(command.command_id)
    assert record_before is not None and record_before.outcome == "PENDING"

    service = ProductRuntimeCommandService(root, RUNTIME)
    binding = replace(service.pin_launch_binding(), execution_basis="FIXED_FAKE_V1")
    with pytest.raises(ProductRuntimeStartupError):
        start_product_runtime(
            root,
            RUNTIME,
            command.command_id,
            expected_launch_binding=binding,
        )

    assert control.get_head() == before
    record_after = control.get_command(command.command_id)
    assert record_after == record_before


def test_codex_capsule_capture_binds_selected_membership_to_claim(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.codex-capsule")
    digest, profiles_root = _configure_codex_capsule(root)
    before_paths = sorted(path.relative_to(profiles_root) for path in profiles_root.rglob("*"))
    generation = _start_product_runtime(
        root, RUNTIME, command.command_id, provider_runtime_digest=digest
    )
    try:
        owner = generation.resources.control.get_head().owner
        assert owner is not None
        assert owner.execution_basis == "FIXED_FAKE_V1"
        capsule_digest = owner.provider_recovery_capsule_digest
        assert capsule_digest is not None
        capsule = load_recovery_capsule(
            generation.resources.invocations, RUNTIME, 1, expected_sha256=capsule_digest
        )
        assert capsule is not None
        assert isinstance(capsule, RecoveryCapsuleV2)
        assert capsule.provider_runtime_digest == digest
        assert capsule.profile_scope_inventory_protocol == (
            "cgroup-v2-codex-slice-directory-inventory-v1"
        )
        assert capsule.project_profiles == tuple(
            sorted((project_id, "profile.codex") for project_id in PROJECTS)
        )
        assert sorted(path.relative_to(profiles_root) for path in profiles_root.rglob("*")) == (
            before_paths
        )
    finally:
        generation._owner_lock.close()


def test_provider_settings_without_codex_membership_fail_before_claim(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.no-codex-member")
    digest, _profiles_root = _configure_codex_capsule(root, selected=False)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id, provider_runtime_digest=digest)
    assert control.get_head() == before


def test_codex_profile_root_mismatch_fails_before_claim(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.codex-root-mismatch")
    digest, _profiles_root = _configure_codex_capsule(root)
    catalog = SQLiteProductCatalog(root / "product-catalog.sqlite")
    record = catalog.get_profile("profile.codex")
    assert record is not None
    catalog.put_profile(
        record.model_copy(
            update={"settings_revision": 2, "profiles_root_ref": str(root / "wrong-root")}
        ),
        1,
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id, provider_runtime_digest=digest)
    assert control.get_head() == before


def test_codex_capsule_uses_resolved_profile_snapshot_before_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.codex-catalog-race")
    digest, _profiles_root = _configure_codex_capsule(root)
    original_resolve = SQLiteProductCatalog.resolve_enabled_set

    def mutate_profile_before_resolution(
        catalog: SQLiteProductCatalog, agent_ids: tuple[str, ...]
    ) -> object:
        if "agent.codex" in agent_ids:
            profile = catalog.get_profile("profile.codex")
            assert profile is not None
            catalog.put_profile(
                profile.model_copy(
                    update={
                        "settings_revision": profile.settings_revision + 1,
                        "profiles_root_ref": str(root / "wrong-root"),
                    }
                ),
                profile.settings_revision,
            )
        return original_resolve(catalog, agent_ids)

    monkeypatch.setattr(
        SQLiteProductCatalog, "resolve_enabled_set", mutate_profile_before_resolution
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id, provider_runtime_digest=digest)
    assert control.get_head() == before


def test_codex_capsule_exact_orphan_retry_and_changed_identity_conflict(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    digest, _profiles_root = _configure_codex_capsule(root)
    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=digest
    ).open_existing()
    first = resources.capture_provider_recovery_capsule(1)
    assert first is not None
    assert resources.capture_provider_recovery_capsule(1) == first
    resources.validate_retained_provider_recovery_capsule(1, first)
    payload = resources.invocations.get_generation_capsule(RUNTIME, 1)
    assert payload is not None
    lock = root.parent / "codex-profiles" / "profile.codex" / "profile.lock"
    replacement = lock.with_suffix(".replacement")
    replacement.touch(mode=0o600)
    replacement.chmod(0o600)
    os.replace(replacement, lock)
    with pytest.raises(ProductResourceBindingError):
        resources.capture_provider_recovery_capsule(1)
    assert resources.invocations.get_generation_capsule(RUNTIME, 1) == payload


def test_retained_capsule_validation_fences_missing_corrupt_and_mismatched_capsules(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    digest, _profiles_root = _configure_codex_capsule(root)
    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=digest
    ).open_existing()
    retained_digest = resources.capture_provider_recovery_capsule(1)
    assert retained_digest is not None

    with pytest.raises(ProductResourceBindingError):
        resources.validate_retained_provider_recovery_capsule(1, "f" * 64)
    with pytest.raises(ProductResourceBindingError):
        resources.validate_retained_provider_recovery_capsule(2, retained_digest)

    with sqlite3.connect(root / "invocations.sqlite") as db:
        db.execute("DROP TRIGGER generation_capsules_no_update")
        db.execute(
            "UPDATE generation_capsules SET payload=? WHERE runtime_id=? AND generation=?",
            (b"{}", RUNTIME, 1),
        )
    with pytest.raises(ProductResourceBindingError):
        resources.validate_retained_provider_recovery_capsule(1, retained_digest)


def test_codex_capsule_changed_settings_conflict_without_overwrite(tmp_path: Path) -> None:
    root, _command = _startup_root(tmp_path, command_id="command.start.settings-conflict")
    digest, _profiles_root = _configure_codex_capsule(root)
    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=digest
    ).open_existing()
    owner_lock_stat = (root / "runtime-owner.lock").stat()
    fixed_digest = resources.fixed_resource_digest(
        (
            owner_lock_stat.st_dev,
            owner_lock_stat.st_ino,
            owner_lock_stat.st_uid,
            stat.S_IMODE(owner_lock_stat.st_mode),
        )
    )
    first = resources.capture_provider_recovery_capsule(1)
    assert first is not None
    payload = resources.invocations.get_generation_capsule(RUNTIME, 1)
    assert payload is not None
    original_capsule = load_recovery_capsule(
        resources.invocations, RUNTIME, 1, expected_sha256=first
    )
    assert isinstance(original_capsule, RecoveryCapsuleV2)
    original_config = json.loads((root / "product-provider-runtime.json").read_bytes())
    original_settings = cast(dict[str, object], original_config["settings"])
    changed_settings = original_settings | {"path": "/bin:/usr/bin"}
    changed = original_config | {"settings": changed_settings}
    assert changed_settings["profiles_root"] == original_settings["profiles_root"]
    assert all(
        changed_settings[key] == original_settings[key]
        for key in original_settings
        if key != "path"
    )
    profile_root = Path(str(original_settings["profiles_root"])) / "profile.codex"
    assert (profile_root / "codex").is_dir()
    assert (profile_root / "home").is_dir()
    assert (profile_root / "profile.lock").is_file()
    assert original_capsule.profiles_root.path == str(Path(str(original_settings["profiles_root"])))
    assert original_capsule.profiles[0].profile_root.path == str(profile_root)
    assert (
        original_capsule.profiles[0].profile_root.device,
        original_capsule.profiles[0].profile_root.inode,
    ) == (profile_root.stat().st_dev, profile_root.stat().st_ino)
    changed_digest = _write_provider_runtime_config(root, changed)
    changed_resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=changed_digest
    ).open_existing()
    changed_resources.validate_retained_provider_recovery_capsule(1, first)
    changed_observation_settings = changed_resources.provider_runtime_observation.settings
    assert changed_observation_settings is not None
    assert changed_observation_settings.profiles_root == Path(
        str(original_settings["profiles_root"])
    )
    assert (
        changed_resources.fixed_resource_digest(
            (
                owner_lock_stat.st_dev,
                owner_lock_stat.st_ino,
                owner_lock_stat.st_uid,
                stat.S_IMODE(owner_lock_stat.st_mode),
            )
        )
        == fixed_digest
    )
    with pytest.raises(ProductResourceBindingError) as error:
        changed_resources.capture_provider_recovery_capsule(1)
    assert isinstance(error.value.__cause__, InvocationStoreConflict)
    assert changed_resources.invocations.get_generation_capsule(RUNTIME, 1) == payload


def test_provider_runtime_change_after_capture_prevents_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.config-race")
    digest, _profiles_root = _configure_codex_capsule(root)
    capture = ProductRuntimeResources.capture_provider_recovery_capsule

    def capture_then_change(resources: ProductRuntimeResources, generation: int) -> str | None:
        result = capture(resources, generation)
        changed = _provider_runtime_config()
        changed["settings"] = cast(dict[str, object], changed["settings"]) | {
            "path": "/bin:/usr/bin"
        }
        _write_provider_runtime_config(root, changed)
        return result

    monkeypatch.setattr(
        ProductRuntimeResources, "capture_provider_recovery_capsule", capture_then_change
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id, provider_runtime_digest=digest)
    assert control.get_head() == before


def test_startup_retains_injected_process_boundary_after_claim(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.boundary.retained")

    async def process_boundary(_profile_id: str) -> BoundaryProof:
        return BoundaryProof(empty=True)

    generation = _start_product_runtime(
        root,
        RUNTIME,
        command.command_id,
        process_boundary=process_boundary,
    )
    try:
        assert generation.process_boundary is process_boundary
        assert all(
            getattr(binding.runner, "_boundary", None) is process_boundary
            for binding in generation.bindings
        )
    finally:
        generation._owner_lock.close()


def test_startup_requires_parent_pinned_launch_binding(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path, command_id="command.start.binding.required")
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    before = control.get_head()
    with pytest.raises(TypeError, match="expected_launch_binding"):
        start_product_runtime(root, RUNTIME, command.command_id)  # type: ignore[call-arg]
    assert control.get_head() == before
    released = LocalOwnerLock(root, existing_only=True).acquire()
    released.close()


def test_startup_refuses_missing_lock_and_keeps_control_unchanged(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path)
    lock_path = root / "runtime-owner.lock"
    lock_path.unlink()
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id)
    assert not lock_path.exists()
    assert control.get_head() == before


def test_startup_wrong_target_and_missing_command_do_not_claim(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path, target_generation=1)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    for command_id in (command.command_id, "command.missing"):
        with pytest.raises(ProductRuntimeStartupError):
            _start_product_runtime(root, RUNTIME, command_id)
        assert control.get_head() == before


def test_startup_wrong_runtime_or_mode_does_not_claim(tmp_path: Path) -> None:
    root = _valid_root(tmp_path, control_mode="FIXTURE_DISPATCH")
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="FIXTURE_DISPATCH"
    )
    now = datetime.now(UTC)
    command = RuntimeCommand(
        command_id="command.start.wrong-mode",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(control, RegisterCommand(command=command))
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id)
    assert control.get_head() == before


def test_startup_wrong_runtime_does_not_claim(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, "runtime.other", command.command_id)
    assert control.get_head() == before


def test_preclaim_resource_failure_leaves_control_state_unchanged(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path)
    (root / "execution.sqlite").unlink()
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id)
    assert control.get_head() == before
    assert not (root / "execution.sqlite").exists()


def test_startup_refuses_nonterminal_previous_owner_without_mutation(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    now = datetime.now(UTC)
    first = RuntimeCommand(
        command_id="command.start.first",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(control, RegisterCommand(command=first))
    identity = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=1, owner_token="a" * 64)
    _apply_control(
        control,
        ClaimStart(
            command_id=first.command_id,
            owner_identity=identity,
            process_identity=read_current_process_identity(),
            execution_basis="FIXED_FAKE_V1",
        ),
    )
    second = RuntimeCommand(
        command_id="command.start.second",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    ProductRuntimeCommandService(root, RUNTIME).register(second)
    before = control.get_head()
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, second.command_id)
    assert control.get_head() == before


def _legacy_v2_metadata_identity(
    name: str, identity: tuple[int, int, int, int]
) -> dict[str, int | str]:
    return {
        "device": identity[0],
        "inode": identity[1],
        "mode": identity[3],
        "name": name,
        "owner": identity[2],
    }


def _legacy_v3_resource_digest(root: Path) -> str:
    paths = product_resources.derive_product_runtime_paths(root)
    manifest_path = root / "product-runtime.json"
    manifest = json.loads(manifest_path.read_bytes())
    project_ids = tuple(item["project_id"] for item in manifest["projects"])
    database_paths = {
        "artifacts.sqlite": paths.artifacts,
        "configuration.sqlite": paths.configuration,
        "execution.sqlite": paths.execution,
        "invocations.sqlite": paths.invocations,
        "product-catalog.sqlite": paths.product_catalog,
        "product-submissions.sqlite": paths.product_submissions,
        "product-task-resumes.sqlite": paths.product_task_resumes,
        "runtime-control.sqlite": paths.runtime_control,
        "tasks.sqlite": paths.tasks,
    }
    root_stat = root.stat()
    manifest_stat = manifest_path.stat()
    owner_lock = (root / "runtime-owner.lock").stat()
    directories = product_resources._check_resource_directories(
        paths, project_ids, allow_missing=False
    )
    payload = {
        "binding_format": 3,
        "directories": [
            _legacy_v2_metadata_identity(name, directories[name]) for name in sorted(directories)
        ],
        "format": "agent-harness-product-fixed-resource-v3",
        "manifest": {
            "device": manifest_stat.st_dev,
            "inode": manifest_stat.st_ino,
            "sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        },
        "mode": "PRODUCT_DISPATCH",
        "owner_lock": _legacy_v2_metadata_identity(
            "runtime-owner.lock",
            (
                owner_lock.st_dev,
                owner_lock.st_ino,
                owner_lock.st_uid,
                stat.S_IMODE(owner_lock.st_mode),
            ),
        ),
        "projects": sorted(project_ids),
        "root": {"device": root_stat.st_dev, "inode": root_stat.st_ino},
        "runtime_id": RUNTIME,
        "stores": [
            {
                "device": database_paths[name].stat().st_dev,
                "inode": database_paths[name].stat().st_ino,
                "name": name,
            }
            for name in sorted(database_paths)
        ],
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


def test_cleanly_stopped_v3_owner_can_claim_a_new_v4_resource_digest(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    cancellation_path = root / "product-task-cancellations.sqlite"
    cancellation_path.unlink()
    v3_digest = _legacy_v3_resource_digest(root)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    now = datetime.now(UTC)
    first = RuntimeCommand(
        command_id="command.start.v3",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(control, RegisterCommand(command=first))
    old_identity = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=1, owner_token="b" * 64)
    _apply_control(
        control,
        ClaimStart(
            command_id=first.command_id,
            owner_identity=old_identity,
            process_identity=read_current_process_identity(),
            resource_digest=v3_digest,
            execution_basis="FIXED_FAKE_V1",
        ),
    )
    _apply_control(control, Ready(command_id=first.command_id, owner_identity=old_identity))
    stop = RuntimeCommand(
        command_id="command.stop.v3",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(control, RegisterCommand(command=stop))
    _apply_control(control, BeginStop(command_id=stop.command_id, owner_identity=old_identity))
    _apply_control(control, ConfirmStop(command_id=stop.command_id, owner_identity=old_identity))
    control_bytes = (root / "runtime-control.sqlite").read_bytes()
    SQLiteProductTaskCancellationStore.initialize(cancellation_path)
    cancellation_path.chmod(0o600)
    assert (root / "runtime-control.sqlite").read_bytes() == control_bytes
    second = RuntimeCommand(
        command_id="command.start.v4",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    ProductRuntimeCommandService(root, RUNTIME).register(second)

    generation = _start_product_runtime(root, RUNTIME, second.command_id)
    try:
        head = generation.resources.control.get_head()
        lock = (root / "runtime-owner.lock").stat()
        assert head.owner is not None
        assert head.owner.state == "RUNNING"
        assert head.owner.identity.generation == 2
        assert head.owner.resource_digest == generation.resources.fixed_resource_digest(
            (lock.st_dev, lock.st_ino, lock.st_uid, stat.S_IMODE(lock.st_mode))
        )
        assert head.owner.resource_digest != v3_digest
    finally:
        generation._owner_lock.close()


def test_abandoned_v3_owner_is_refused_after_cancellation_store_provisioning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    cancellation_path = root / "product-task-cancellations.sqlite"
    cancellation_path.unlink()
    v3_digest = _legacy_v3_resource_digest(root)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    first = _runtime_command("command.start.v3-owner", "START", 0).model_copy(
        update={"execution_basis": "FIXED_FAKE_V1"}
    )
    _apply_control(control, RegisterCommand(command=first))
    old_identity = RuntimeOwnerIdentity(runtime_id=RUNTIME, generation=1, owner_token="c" * 64)
    _apply_control(
        control,
        ClaimStart(
            command_id=first.command_id,
            owner_identity=old_identity,
            process_identity=read_current_process_identity(),
            resource_digest=v3_digest,
            execution_basis="FIXED_FAKE_V1",
        ),
    )
    _apply_control(control, Ready(command_id=first.command_id, owner_identity=old_identity))
    prior_owner = control.get_head().owner
    assert prior_owner is not None
    SQLiteProductTaskCancellationStore.initialize(cancellation_path)
    cancellation_path.chmod(0o600)
    second = RuntimeCommand(
        command_id="command.start.after-v2-owner",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(hours=1),
    )
    ProductRuntimeCommandService(root, RUNTIME).register(second)
    before = control.get_head()
    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        lambda _identity: type("Observation", (), {"status": "ABSENT"})(),
    )
    monkeypatch.setattr(
        product_recovery,
        "read_current_process_identity",
        lambda: prior_owner.process.model_copy(update={"pid": prior_owner.process.pid + 1}),
    )

    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, second.command_id)

    assert control.get_head() == before


@pytest.mark.parametrize("process_status", ("ABSENT", "DIFFERENT_IDENTITY"))
def test_startup_recovers_abandoned_owner_before_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_status: Literal["ABSENT", "DIFFERENT_IDENTITY"],
) -> None:
    root, first = _startup_root(tmp_path)
    generation = _start_product_runtime(root, RUNTIME, first.command_id)
    generation._owner_lock.close()
    prior_owner = generation.resources.control.get_head().owner
    assert prior_owner is not None
    second = RuntimeCommand(
        command_id="command.start.after-abandonment",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(hours=1),
    )
    ProductRuntimeCommandService(root, RUNTIME).register(second)
    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        lambda identity: type("Observation", (), {"status": process_status})(),
    )
    monkeypatch.setattr(
        product_recovery,
        "read_current_process_identity",
        lambda: prior_owner.process.model_copy(update={"pid": prior_owner.process.pid + 1}),
    )

    recovered = _start_product_runtime(root, RUNTIME, second.command_id)
    head = recovered.resources.control.get_head()
    assert head.owner is not None and head.owner.identity == recovered.owner_identity
    assert head.owner.state == "RUNNING" and head.recovery_only is False
    assert head.last_generation == 2
    recovered._owner_lock.close()


@pytest.mark.parametrize("process_status", ("MATCH", "UNKNOWN"))
def test_startup_keeps_start_pending_when_prior_process_is_present_or_unknown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process_status: Literal["MATCH", "UNKNOWN"],
) -> None:
    root, first = _startup_root(tmp_path)
    generation = _start_product_runtime(root, RUNTIME, first.command_id)
    generation._owner_lock.close()
    second = RuntimeCommand(
        command_id="command.start.uncertain-owner",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(hours=1),
    )
    ProductRuntimeCommandService(root, RUNTIME).register(second)
    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        lambda _identity: type("Observation", (), {"status": process_status})(),
    )
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()

    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, second.command_id)

    assert control.get_head() == before
    pending = control.get_command(second.command_id)
    assert pending is not None and pending.outcome == "PENDING"


def test_completed_recovery_marker_requires_fresh_process_observation_and_rescan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, first = _startup_root(tmp_path)
    generation = _start_product_runtime(root, RUNTIME, first.command_id)
    generation._owner_lock.close()
    prior_owner = generation.resources.control.get_head().owner
    assert prior_owner is not None
    second = RuntimeCommand(
        command_id="command.start.retry-recovery",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=1,
        requested_at=datetime.now(UTC),
        deadline=datetime.now(UTC) + timedelta(hours=1),
    )
    ProductRuntimeCommandService(root, RUNTIME).register(second)

    observations: list[str] = []

    def observe_owner(_identity: Any) -> Any:
        observations.append("observed")
        return type("Observation", (), {"status": "ABSENT"})()

    monkeypatch.setattr(
        product_recovery,
        "observe_process",
        observe_owner,
    )
    monkeypatch.setattr(
        product_recovery,
        "read_current_process_identity",
        lambda: prior_owner.process.model_copy(update={"pid": prior_owner.process.pid + 1}),
    )
    scans: list[str] = []
    scan_projects = product_recovery._scan_projects

    async def count_scan(
        resources: ProductRuntimeResources,
        boundary: Any,
        typed_process_boundary: Any = None,
        process_boundary_context: Any = None,
    ) -> Any:
        scans.append("scan")
        return await scan_projects(
            resources, boundary, typed_process_boundary, process_boundary_context
        )

    monkeypatch.setattr(product_recovery, "_scan_projects", count_scan)
    apply_claim = product_startup._apply_claim
    failed_once = False

    def interrupt_first_claim(*args: Any, **kwargs: Any) -> None:
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise RuntimeError("simulated stop before CLAIM_START")
        apply_claim(*args, **kwargs)

    monkeypatch.setattr(product_startup, "_apply_claim", interrupt_first_claim)
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, second.command_id)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    marker = control.get_head()
    assert marker.recovery_only is True
    assert marker.owner is not None and marker.owner.state == "FAILED"
    assert len(scans) == 1 and len(observations) == 1

    retried = _start_product_runtime(root, RUNTIME, second.command_id)
    assert len(scans) == 2 and len(observations) == 2
    assert retried.owner_identity.generation == 2
    retried._owner_lock.close()


def test_concurrent_start_attempts_claim_only_one_generation(tmp_path: Path) -> None:
    root, command = _startup_root(tmp_path)

    def attempt() -> ProductRuntimeGeneration | ProductRuntimeStartupError:
        try:
            return _start_product_runtime(root, RUNTIME, command.command_id)
        except ProductRuntimeStartupError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.map(lambda _index: attempt(), range(2)))
    generations = [item for item in results if isinstance(item, ProductRuntimeGeneration)]
    errors = [item for item in results if isinstance(item, ProductRuntimeStartupError)]
    assert len(generations) == 1
    assert len(errors) == 1
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    head = control.get_head()
    assert head.last_generation == 1
    assert head.owner is not None and head.owner.state == "RUNNING"
    generations[0]._owner_lock.close()


def test_failure_after_ready_records_recovery_not_terminal_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, command = _startup_root(tmp_path)

    def fail_generation(
        _resources: ProductRuntimeResources, _lock: LocalOwnerLock, _identity: RuntimeOwnerIdentity
    ) -> None:
        raise ProductRuntimeGenerationError("injected constructor failure")

    monkeypatch.setattr(product_startup, "ProductRuntimeGeneration", fail_generation)
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id)
    head = control.get_head()
    record = control.get_command(command.command_id)
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert record is not None and record.outcome == "SUCCEEDED"
    assert head.owner.state not in ("STOPPED", "FAILED")


def test_ambiguous_claim_commit_is_reconciled_to_recovery_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, command = _startup_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    monkeypatch.setattr(ProductRuntimeResourceFactory, "open_existing", lambda _self: resources)
    original_apply = resources.control.apply

    def commit_then_raise(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        receipt = original_apply(request)
        if request.operation.operation == "CLAIM_START":
            raise RuntimeError("injected ambiguous claim response")
        return receipt

    setattr(resources.control, "apply", commit_then_raise)
    with pytest.raises(ProductRuntimeStartupError):
        _start_product_runtime(root, RUNTIME, command.command_id)
    head = resources.control.get_head()
    record = resources.control.get_command(command.command_id)
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert record is not None and record.outcome == "UNKNOWN"
    assert head.owner.state not in ("FAILED", "STOPPED")


@pytest.fixture
def running_generation(
    tmp_path: Path,
) -> Iterator[
    tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ]
]:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    lease = LocalOwnerLock(root).acquire()
    identity = RuntimeOwnerIdentity(
        runtime_id=RUNTIME,
        generation=1,
        owner_token="a" * 64,
    )
    now = datetime.now(UTC)
    start = RuntimeCommand(
        command_id="command.start",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(resources.control, RegisterCommand(command=start))
    _apply_control(
        resources.control,
        ClaimStart(
            command_id=start.command_id,
            owner_identity=identity,
            process_identity=read_current_process_identity(),
            execution_basis="FIXED_FAKE_V1",
        ),
    )
    _apply_control(resources.control, Ready(command_id=start.command_id, owner_identity=identity))
    generation = ProductRuntimeGeneration(resources, lease, identity)
    yield root, resources, lease, identity, generation
    lease.close()


def _invocation_key(project_id: str = "project.alpha") -> ProviderInvocationKey:
    return ProviderInvocationKey(
        scope=RunScope(project_id=project_id, task_id="task.handoff", run_id="run.handoff"),
        attempt_id="attempt.handoff",
        request_id="request.handoff",
    )


async def _handoff(
    generation: ProductRuntimeGeneration,
    submit: Callable[[], Awaitable[object]],
) -> tuple[DispatchHandoffResult, list[bool]]:
    marked: list[bool] = []

    async def mark_dispatched() -> None:
        marked.append(True)

    result = await generation.handoff.handoff(
        generation.generation,
        _invocation_key(),
        mark_dispatched,
        submit,
    )
    return result, marked


@pytest.mark.asyncio
async def test_generation_binds_one_handoff_and_generation_to_all_projects(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
) -> None:
    _, resources, _, _, generation = running_generation
    assert len(generation.bindings) == 2
    assert generation.generation == "1"
    bound_runners = [cast(ProductRunner, binding.runner) for binding in generation.bindings]
    assert all(runner._dispatch_handoff is generation.handoff for runner in bound_runners)
    assert all(runner._dispatch_generation == generation.generation for runner in bound_runners)
    assert all(runner._process_use_gate is generation.process_use_gate for runner in bound_runners)
    assert all(runner._process_use_generation == generation.generation for runner in bound_runners)
    assert not hasattr(generation, "confirm_stopped")
    agent = resources.catalog.get_agent("agent.fake")
    profile = resources.catalog.get_profile("profile.fake")
    assert agent is not None and profile is not None
    for binding in generation.bindings:
        runner = cast(ProductRunner, binding.runner)
        adapter = runner._adapter_factory(
            AdapterContext(
                task_key=TaskKey(project_id=binding.project_id, task_id="task.fake"),
                agent=agent.agent,
                profile=profile.profile,
                workspace_resolver=lambda _reference: Path("/unused"),
            )
        )
        assert isinstance(adapter, FakeProviderAdapter)
        assert adapter.effect_calls == 0


@pytest.mark.asyncio
async def test_stop_closes_new_visits_and_drains_an_admitted_fake_visit(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    tmp_path: Path,
) -> None:
    from product_runner_support import make_env, submit

    _, resources, _, _, generation = running_generation
    env = make_env(tmp_path / "runner")
    active_key = await submit(env, task_id="task.active")
    later_key = await submit(env, task_id="task.later")
    release_fake = asyncio.Event()
    active_adapters: list[Any] = []

    def build_active_adapter(context: Any) -> Any:
        adapter = env.scripted(gate=release_fake)(context)
        active_adapters.append(adapter)
        return adapter

    env.factory_queue.extend([build_active_adapter, env.fake("SUCCESS")])
    env.runner = env.new_runner(
        process_use_gate=generation.process_use_gate,
        process_use_generation=generation.generation,
    )
    active_visit = asyncio.create_task(
        env.runner.run(active_key, cancellation=generation.cancellation)
    )
    for _ in range(200):
        if active_adapters and active_adapters[0].executed:
            break
        await asyncio.sleep(0.01)
    assert active_adapters and active_adapters[0].executed
    assert generation.process_use_gate._active_lease is not None
    assert not active_visit.done()

    _register_stop(resources.control)
    await generation.stop("command.stop")
    assert generation.process_use_gate.admission_closed
    assert generation.cancellation.is_set()
    assert not active_visit.done()

    later_head = env.task_store.get_task(later_key)
    assert later_head is not None
    later_revision = later_head.storage_revision
    later_bundle = env.bundle(task_id="task.later")
    outcome = await asyncio.wait_for(env.runner.run(later_key), timeout=1)
    assert outcome.status == "DISPATCH_FENCED"
    assert outcome.task_state == "RUNNING"
    later_head_after = env.task_store.get_task(later_key)
    assert later_head_after is not None
    assert later_head_after.storage_revision == later_revision
    assert env.bundle(task_id="task.later") == later_bundle
    assert len(env.factory_queue) == 1
    assert len(env.contexts) == 1

    release_fake.set()
    active_outcome = await active_visit
    assert active_outcome.status in ("DISPATCH_FENCED", "WAITING_FOR_APPROVAL")
    assert generation.process_use_gate._active_lease is None


@pytest.mark.asyncio
async def test_recovery_fence_closes_admission_and_leaves_active_visit_to_drain(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    tmp_path: Path,
) -> None:
    from product_runner_support import make_env, submit

    root, resources, _, _, generation = running_generation
    env = make_env(tmp_path / "runner")
    active_key = await submit(env, task_id="task.active")
    later_key = await submit(env, task_id="task.later")
    release_fake = asyncio.Event()
    active_adapters: list[Any] = []

    def build_active_adapter(context: Any) -> Any:
        adapter = env.scripted(gate=release_fake)(context)
        active_adapters.append(adapter)
        return adapter

    env.factory_queue.extend([build_active_adapter, env.fake("SUCCESS")])
    env.runner = env.new_runner(
        process_use_gate=generation.process_use_gate,
        process_use_generation=generation.generation,
    )
    active_visit = asyncio.create_task(
        env.runner.run(active_key, cancellation=generation.cancellation)
    )
    for _ in range(200):
        if active_adapters and active_adapters[0].executed:
            break
        await asyncio.sleep(0.01)
    assert active_adapters and active_adapters[0].executed
    active_lease = generation.process_use_gate._active_lease
    assert active_lease is not None and not active_visit.done()

    manifest = root / "product-runtime.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    assert not await generation._generation_is_active(generation.generation)
    assert generation.process_use_gate.admission_closed
    assert generation.process_use_gate._active_lease is active_lease
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"

    later_head = env.task_store.get_task(later_key)
    assert later_head is not None
    later_revision = later_head.storage_revision
    later_bundle = env.bundle(task_id="task.later")
    outcome = await asyncio.wait_for(env.runner.run(later_key), timeout=1)
    assert outcome.status == "DISPATCH_FENCED"
    later_head_after = env.task_store.get_task(later_key)
    assert later_head_after is not None and later_head_after.storage_revision == later_revision
    assert env.bundle(task_id="task.later") == later_bundle
    assert len(env.factory_queue) == 1

    release_fake.set()
    active_outcome = await active_visit
    assert active_outcome.status == "DISPATCH_FENCED"
    assert generation.process_use_gate._active_lease is None


def test_generation_rejects_owner_record_for_another_process(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    lease = LocalOwnerLock(root).acquire()
    identity = RuntimeOwnerIdentity(
        runtime_id=RUNTIME,
        generation=1,
        owner_token="b" * 64,
    )
    now = datetime.now(UTC)
    start = RuntimeCommand(
        command_id="command.start",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="START",
        target_generation=0,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(resources.control, RegisterCommand(command=start))
    process = read_current_process_identity()
    wrong_process = process.model_copy(update={"pid": process.pid + 1})
    _apply_control(
        resources.control,
        ClaimStart(
            command_id=start.command_id,
            owner_identity=identity,
            process_identity=wrong_process,
            execution_basis="FIXED_FAKE_V1",
        ),
    )
    _apply_control(resources.control, Ready(command_id=start.command_id, owner_identity=identity))
    try:
        with pytest.raises(ProductRuntimeGenerationError):
            ProductRuntimeGeneration(resources, lease, identity)
    finally:
        lease.close()


def test_generation_rejects_owner_lock_from_another_root(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    tmp_path: Path,
) -> None:
    root, resources, held_lease, identity, _ = running_generation
    held_lease.close()
    other_root = tmp_path / "other-state"
    other_root.mkdir(mode=0o700)
    other_lease = LocalOwnerLock(other_root).acquire()
    actual_lease = LocalOwnerLock(root).acquire()
    try:
        with pytest.raises(ProductRuntimeGenerationError):
            ProductRuntimeGeneration(resources, other_lease, identity)
    finally:
        actual_lease.close()
        other_lease.close()


@pytest.mark.asyncio
async def test_begin_stop_serializes_with_handoff_and_fences_later_send(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    _register_stop(resources.control)
    send_started = asyncio.Event()
    release_send = asyncio.Event()
    cancellation_at_begin: list[bool] = []
    original_apply = resources.control.apply

    def observe_apply(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        if isinstance(request.operation, BeginStop):
            cancellation_at_begin.append(generation.cancellation.is_set())
        return original_apply(request)

    monkeypatch.setattr(resources.control, "apply", observe_apply)

    async def submit() -> object:
        send_started.set()
        await release_send.wait()
        return "local fake acknowledgment"

    in_flight = asyncio.create_task(_handoff(generation, submit))
    await send_started.wait()
    stop = asyncio.create_task(generation.stop("command.stop"))
    await asyncio.sleep(0)
    assert not stop.done()
    assert not generation.cancellation.is_set()
    before_stop = resources.control.get_head()
    assert before_stop.owner is not None and before_stop.owner.state == "RUNNING"
    release_send.set()
    result, marked = await in_flight
    await stop
    assert result.status == "ACKNOWLEDGED"
    assert marked == [True]
    assert cancellation_at_begin == [False]
    after_stop = resources.control.get_head()
    assert after_stop.owner is not None and after_stop.owner.state == "STOPPING"
    assert generation.stop_committed
    assert generation.cancellation.is_set()

    sent_again = False

    async def later_send() -> object:
        nonlocal sent_again
        sent_again = True
        return None

    result, _ = await _handoff(generation, later_send)
    assert result.status == "NOT_STARTED"
    assert not sent_again


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "final_anchor_change",
    [
        "none",
        "race_absent",
        "cancellation",
        "profile_lock",
        "complete",
        "ambiguous_terminal",
        "ambiguous_changed",
        "phase_during_output_close",
        "output_timeout",
        "nonempty",
        "wrong_unit",
        "cgroup_mismatch",
        "cancel",
    ],
)
async def test_generation_operation_source_reads_codex_running_head_and_rejects_unverified_stop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    final_anchor_change: str,
) -> None:
    root = _valid_root(tmp_path)
    provider_digest, profiles_root = _configure_codex_capsule(root)
    seed_eligible(profiles_root, "profile.codex")
    resources = ProductRuntimeResourceFactory(
        root, RUNTIME, expected_provider_runtime_digest=provider_digest
    ).open_existing()
    owner_lock = LocalOwnerLock(root).acquire()
    identity = RuntimeOwnerIdentity(
        runtime_id=RUNTIME,
        generation=1,
        owner_token="c" * 64,
    )
    profile_lock: ProfileLock | None = None
    try:
        capsule_digest = resources.capture_provider_recovery_capsule(1)
        assert capsule_digest is not None
        capsule = load_recovery_capsule(
            resources.invocations, RUNTIME, 1, expected_sha256=capsule_digest
        )
        assert isinstance(capsule, RecoveryCapsuleV2)
        now = datetime.now(UTC)
        start = RuntimeCommand(
            command_id="command.start.codex-source",
            runtime_id=RUNTIME,
            actor_ref="user.owner",
            operation="START",
            target_generation=0,
            requested_at=now,
            deadline=now + timedelta(hours=1),
            execution_basis="CODEX_PROCESS_BOUND_V1",
        )
        _apply_control(resources.control, RegisterCommand(command=start))
        owner_file = (root / "runtime-owner.lock").stat()
        resource_digest = resources.fixed_resource_digest(
            (
                owner_file.st_dev,
                owner_file.st_ino,
                owner_file.st_uid,
                stat.S_IMODE(owner_file.st_mode),
            )
        )
        _apply_control(
            resources.control,
            ClaimStart(
                command_id=start.command_id,
                owner_identity=identity,
                process_identity=read_current_process_identity(),
                resource_digest=resource_digest,
                provider_recovery_capsule_digest=capsule_digest,
                execution_basis="CODEX_PROCESS_BOUND_V1",
            ),
        )
        _apply_control(
            resources.control, Ready(command_id=start.command_id, owner_identity=identity)
        )
        manager_root = (
            f"/user.slice/user-{capsule.runtime_uid}.slice/user@{capsule.runtime_uid}.service"
        )
        typed = SimpleNamespace(
            manager_control_group_root=manager_root,
            manager_control_group_root_identity=_manager_root_identity(capsule, manager_root),
        )
        pins = ProductOwnerOperationPins(
            owner_identity=identity,
            owner_process=read_current_process_identity(),
            execution_basis="CODEX_PROCESS_BOUND_V1",
            resource_digest=resource_digest,
            provider_id="provider.codex",
            profile_id="profile.codex",
            settings_digest=resources.provider_runtime_observation.digest or "",
            capsule=capsule,
            capsule_digest=capsule_digest,
            manager_anchor_identity=_manager_snapshot(typed, capsule, now),
        )
        key = TaskKey(project_id=PROJECTS[0], task_id="task.phase-source")
        invocation_key = ProviderInvocationKey(
            scope=RunScope(project_id=PROJECTS[0], task_id=key.task_id, run_id="run.phase"),
            attempt_id="attempt.phase",
            request_id="request.phase",
        )
        operation = TaskOwnerOperation(
            task_key=key,
            invocation_key=invocation_key,
            attempt_id=invocation_key.attempt_id,
            plan_digest="e" * 64,
            profile_id="profile.codex",
        )
        runner = cast(ProductRunner, resources.bindings[0].runner)
        gate = ProductProcessUseGate("1")
        lease = await gate.acquire("1")
        with runner._lock(key) as task_lock:
            owner_task = asyncio.current_task()
            assert owner_task is not None
            binding = _OwnerOperationBinding(
                owner_task=owner_task,
                task_key=key,
                task_lock=task_lock,
                lease=lease,
                generation="1",
                pins=pins,
                kind="TASK",
                operation=operation,
            )
            source = _ProductGenerationOperationSource(
                resources, owner_lock, identity, asyncio.Event()
            )
            source.validate(binding, for_launch=True)

            typed_intent, parent_intent = build_process_use_intent_v2(
                capsule,
                "profile.codex",
                manager_root,
                _manager_root_identity(capsule, manager_root),
                invocation_key=invocation_key,
                intent_at=now,
            )
            assert isinstance(typed_intent, TaskAttemptProcessUseIntentV2)
            request_profile_lock = capsule.profiles[0].lock
            lock_identity = HeldProfileLockIdentity(
                profile_id="profile.codex",
                device=request_profile_lock.device,
                inode=request_profile_lock.inode,
                uid=request_profile_lock.owner_uid,
                file_type=stat.S_IFREG,
                mode=request_profile_lock.mode,
                link_count=1,
            )
            request = TaskProcessUseLaunchRequest(
                request_id="owner.source.request",
                runtime_id=RUNTIME,
                generation_id="1",
                capsule_digest=capsule_digest,
                provider_id="provider.codex",
                profile_id="profile.codex",
                settings_digest=resources.provider_runtime_observation.digest or "",
                argv=("/usr/bin/codex", "app-server"),
                environment={"PATH": "/usr/bin"},
                cwd="/tmp/project",
                profile_lock=lock_identity,
                invocation_key=invocation_key,
                attempt_id=invocation_key.attempt_id,
                plan_digest="e" * 64,
            )
            acquired_profile_lock = acquire_profile_lock_only(
                Path(capsule.profiles_root.path), "profile.codex"
            )
            assert isinstance(acquired_profile_lock, ProfileLock)
            profile_lock = acquired_profile_lock
            resources.invocations.create_process_use_intent(parent_intent)
            observed = _observation_v2(typed_intent, capsule)
            event = resources.invocations.append_process_use_event(
                ProviderProcessUseEventInput(
                    process_use_id=parent_intent.process_use_id,
                    sequence=1,
                    event_kind="OBSERVED",
                    event_payload=encode_observed_process_use_v2(
                        observed, parent_intent, typed_intent, capsule
                    ),
                    recorded_at=now,
                )
            )
            record = resources.invocations.get_process_use(parent_intent.process_use_id)
            assert record is not None and record.events == (event,)
            real_process: asyncio.subprocess.Process | None = None
            stdout_reader: asyncio.StreamReader | None = None
            stderr_reader: asyncio.StreamReader | None = None
            if final_anchor_change in (
                "complete",
                "ambiguous_terminal",
                "phase_during_output_close",
                "output_timeout",
                "cancel",
            ):
                real_process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    (
                        "import os, sys; sys.stdin.buffer.read(1); "
                        "os.write(1, b'o' * 15000); os.write(2, b'e' * 15000)"
                    ),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=4096,
                )
                assert real_process.stdin is not None
                stdout_reader = real_process.stdout
                stderr_reader = real_process.stderr
                assert stdout_reader is not None and stderr_reader is not None
                for reader in (stdout_reader, stderr_reader):
                    transport = getattr(reader, "_transport", None)
                    pipe = transport.get_extra_info("pipe") if transport is not None else None
                    assert pipe is not None
                    fcntl.fcntl(pipe.fileno(), fcntl.F_SETPIPE_SZ, 32768)
                real_process.stdin.write(b"x")
                await real_process.stdin.drain()
                real_process.stdin.close()
                while real_process.returncode is None:
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0)
                assert getattr(stdout_reader, "_paused", False)
                assert getattr(stderr_reader, "_paused", False)
                streams = AppServerStreams.from_asyncio_streams(
                    real_process.stdin, stdout_reader, stderr_reader
                )
            else:
                streams = AppServerStreams(
                    AppServerStdin(cast(Any, object())),
                    AppServerReader(asyncio.StreamReader()),
                    AppServerReader(asyncio.StreamReader()),
                )
            placement = ProcessUseLaunchPlacement(request.request_id, "result.source", streams)
            session = ExternalAppServerClient(
                streams, check_outgoing=lambda _method, _params: OutgoingVerdict(True)
            )
            receipt = await session.close()
            assert receipt is not None

            class _Supervisor:
                async def finish(self, *_args: Any, **_kwargs: Any) -> None:
                    return None

                async def abort(self, *_args: Any, **_kwargs: Any) -> None:
                    return None

                async def wait_for_process_exit(self) -> bool:
                    return False

                async def close_output_endpoints_after_proven_empty(self, _ticket: object) -> bool:
                    return True

                def release_after_proven_empty(self, _ticket: object) -> None:
                    return None

            evidence = OwnerOperationLaunchEvidence(
                placement=placement,
                supervisor=_Supervisor(),
                supervisor_request_id=placement.request_id,
                supervisor_result_id=placement.result_id,
                typed_intent=typed_intent,
                process_use_record=record,
                observed=observed,
                observed_event=event,
                manager_anchor_identity=_manager_snapshot(typed_intent, capsule, now),
            )
            scope_supervisor: Any | None = None
            if final_anchor_change in (
                "complete",
                "ambiguous_terminal",
                "phase_during_output_close",
                "output_timeout",
                "nonempty",
                "wrong_unit",
                "cgroup_mismatch",
                "cancel",
            ):

                class _Process:
                    returncode = 0

                    async def wait(self) -> int:
                        return 0

                scope_supervisor = cast(Any, object.__new__(ProcessScopeSupervisor))
                scope_supervisor._request_id = placement.request_id
                scope_supervisor._result_id = placement.result_id
                scope_supervisor._owner_task = owner_task
                scope_supervisor._streams = streams
                scope_supervisor._resolution_request = ScopeResolutionRequest(
                    request_id=placement.request_id,
                    result_id=placement.result_id,
                    resolution="ABORT",
                )
                scope_supervisor._resolution_join = receipt
                scope_supervisor._resolution_result = LifecycleResult(
                    Resolution.UNRESOLVED,
                    reason=(
                        "accepted exact-unit cleanup and fresh emptiness evidence are unavailable"
                    ),
                )
                scope_supervisor._scope = SimpleNamespace(settings=SimpleNamespace(kill_wait=1))
                scope_supervisor._process = real_process or _Process()
                scope_supervisor._stdout_reader = stdout_reader
                scope_supervisor._stderr_reader = stderr_reader
                scope_supervisor._process_exited = False
                scope_supervisor._output_endpoints_finalized = False
                scope_supervisor._stdout_finalize_task = None
                scope_supervisor._stderr_finalize_task = None
                scope_supervisor._watcher = asyncio.create_task(asyncio.sleep(0))
                await scope_supervisor._watcher
                scope_supervisor._process_waited = False
                scope_supervisor._process_wait_task = None
                scope_supervisor._lock = profile_lock.duplicate_for_supervisor()
                evidence = replace(evidence, supervisor=scope_supervisor)
            binding.launch_request = request
            binding.profile_lock = profile_lock
            binding.launch_evidence = evidence
            binding.placement = placement
            binding.session_join = receipt
            binding.resolution_request = ProcessUseResolutionRequest(
                request_id=request.request_id,
                result_id=placement.result_id,
                resolution="ABORT",
            )
            coordinator = ProductOwnerOperationCoordinator(
                "1",
                pins,
                lambda _request, _lock: asyncio.sleep(0, result=evidence),
                lambda _request, _receipt: asyncio.sleep(0, result=None),
                generation_source=source,
            )
            coordinator._active_binding = binding
            bad_streams = AppServerStreams(
                AppServerStdin(cast(Any, object())),
                AppServerReader(asyncio.StreamReader()),
                AppServerReader(asyncio.StreamReader()),
            )
            bad_receipt = await ExternalAppServerClient(
                bad_streams, check_outgoing=lambda _method, _params: OutgoingVerdict(True)
            ).close()
            assert bad_receipt is not None
            binding.session_join = bad_receipt
            with pytest.raises(ProductOwnerOperationError, match="joined placement"):
                coordinator._issue_active_cleanup_guard()
            binding.session_join = receipt

            guard = coordinator._issue_active_cleanup_guard()
            assert guard._stop_facts()[0] is evidence
            foreign_result: list[type[BaseException] | None] = []

            async def foreign_task() -> None:
                try:
                    coordinator._issue_active_cleanup_guard()
                except BaseException as error:
                    foreign_result.append(type(error))

            await asyncio.create_task(foreign_task())
            assert foreign_result == [ProductOwnerOperationError]

            anchor_revalidation_count = 0

            async def revalidate_anchor() -> ManagerAnchorSnapshot:
                nonlocal anchor_revalidation_count
                anchor_revalidation_count += 1
                if anchor_revalidation_count == 3:
                    if final_anchor_change == "cancellation":
                        source.cancellation.set()
                    elif final_anchor_change == "profile_lock":
                        assert profile_lock is not None
                        profile_lock.release()
                return pins.manager_anchor_identity

            anchor = PinnedManagerAnchor(
                before=pins.manager_anchor_identity,
                _capsule_digest=capsule_digest,
                _revalidator=revalidate_anchor,
                _held_fds=(),
            )
            object.__setattr__(
                anchor,
                "_stop_capability",
                _ExactUnitStopCapability(
                    unit_name=typed_intent.unit_name,
                    systemctl_fd=-1,
                    environment={"PATH": "/usr/bin"},
                    timeout=10,
                ),
            )
            stop_calls: list[str] = []

            async def stop_exact(unit_name: str) -> None:
                stop_calls.append(unit_name)
                if final_anchor_change == "ambiguous_terminal":
                    raise ExactUnitStopUncertainError("simulated joined timeout")
                if final_anchor_change == "ambiguous_changed":
                    raise ExactUnitStopUncertainError("simulated joined timeout")
                raise RuntimeError("simulated ambiguous exact stop result")

            object.__setattr__(anchor, "_stop_exact_unit", stop_exact)
            forged_guard = type(guard)(coordinator, binding)
            with pytest.raises(TypeError, match="owner-issued authority"):
                await unit_stopper._request_stop_active_exact_unit(forged_guard, anchor)

            @contextlib.asynccontextmanager
            async def pinned_anchor(_intent: object, _parent: object, _capsule: object) -> Any:
                yield anchor

            monkeypatch.setattr(product_owner_operation, "pinned_manager_anchor", pinned_anchor)
            active_observation = UnitPresentActiveObservation(
                status="PRESENT_ACTIVE",
                unit_id=typed_intent.unit_name,
                unit_name=typed_intent.unit_name,
                description=expected_unit_description(
                    typed_intent.process_use_id,
                    typed_intent.launch_token,
                    typed_intent.capsule_digest,
                ),
                slice="codex.slice",
                invocation_id=observed.invocation_id,
                load_state="loaded",
                active_state="active",
                sub_state="running",
                job_id=0,
                job_path="/",
                control_group=typed_intent.expected_control_group,
                observed_at=now,
            )
            observation_count = 0

            async def observe_exact(*_args: Any) -> object:
                nonlocal observation_count
                observation_count += 1
                if final_anchor_change == "race_absent" and observation_count == 2:
                    from agent_harness.providers.codex.process_use import UnitAbsentObservation

                    return UnitAbsentObservation(
                        status="ABSENT",
                        unit_name=typed_intent.unit_name,
                        load_state="not-found",
                        observed_at=now + timedelta(microseconds=2),
                    )
                if (
                    final_anchor_change in ("ambiguous_terminal", "ambiguous_changed")
                    and observation_count == 3
                ):
                    return UnitPresentStoppedObservation(
                        status="PRESENT_STOPPED",
                        unit_id=typed_intent.unit_name,
                        unit_name=typed_intent.unit_name,
                        description=observed.unit_description,
                        slice="codex.slice",
                        invocation_id=(
                            "abcdefabcdefabcdefabcdefabcdefab"
                            if final_anchor_change == "ambiguous_changed"
                            else observed.invocation_id
                        ),
                        load_state="loaded",
                        active_state="inactive",
                        sub_state="dead",
                        job_id=0,
                        job_path="/",
                        control_group=observed.control_group,
                        observed_at=now + timedelta(microseconds=3),
                    )
                return active_observation

            monkeypatch.setattr(unit_stopper, "observe_exact_unit", observe_exact)
            monkeypatch.setattr(product_owner_operation, "observe_exact_unit", observe_exact)
            if final_anchor_change in (
                "complete",
                "ambiguous_terminal",
                "phase_during_output_close",
                "output_timeout",
                "nonempty",
                "wrong_unit",
                "cgroup_mismatch",
                "cancel",
            ):

                async def no_stop(
                    _guard: object, _anchor: PinnedManagerAnchor, *, _unit_observer: Any = None
                ) -> unit_stopper.UnitStopResult:
                    return unit_stopper.UnitStopResult(
                        status="NO_STOP", unit_name=typed_intent.unit_name
                    )

                proof_observations = 0
                cancellation_triggered = False
                proof_waiting = asyncio.Event()

                async def observe_proof(*_args: Any) -> UnitPresentStoppedObservation:
                    nonlocal cancellation_triggered, proof_observations
                    proof_observations += 1
                    if final_anchor_change == "cancel" and not cancellation_triggered:
                        cancellation_triggered = True
                        proof_waiting.set()
                        await asyncio.Event().wait()
                    observed_at = now + timedelta(microseconds=proof_observations * 3)
                    return UnitPresentStoppedObservation(
                        status="PRESENT_STOPPED",
                        unit_id=typed_intent.unit_name,
                        unit_name=typed_intent.unit_name,
                        description=observed.unit_description,
                        slice="codex.slice",
                        invocation_id=(
                            "ffffffffffffffffffffffffffffffff"
                            if final_anchor_change == "wrong_unit"
                            else observed.invocation_id
                        ),
                        load_state="loaded",
                        active_state="inactive",
                        sub_state="dead",
                        job_id=0,
                        job_path="/",
                        control_group=observed.control_group,
                        observed_at=observed_at,
                    )

                if final_anchor_change != "ambiguous_terminal":
                    monkeypatch.setattr(unit_stopper, "_request_stop_active_exact_unit", no_stop)
                if final_anchor_change == "ambiguous_terminal":

                    async def observe_for_ambiguous_stop(*args: Any) -> object:
                        if observation_count < 3:
                            return await observe_exact(*args)
                        return await observe_proof(*args)

                    monkeypatch.setattr(
                        product_owner_operation, "observe_exact_unit", observe_for_ambiguous_stop
                    )
                else:
                    monkeypatch.setattr(
                        product_owner_operation, "observe_exact_unit", observe_proof
                    )

                def snapshot() -> CgroupV2SubtreeSnapshot:
                    if final_anchor_change == "nonempty":
                        observation: Any = CgroupSubtreePopulatedNonempty(
                            status="POPULATED_NONEMPTY",
                            control_group=typed_intent.expected_control_group,
                            populated=1,
                        )
                    else:
                        observation = CgroupSubtreePopulatedEmpty(
                            status="POPULATED",
                            control_group=(
                                f"{typed_intent.expected_control_group}.foreign"
                                if final_anchor_change == "cgroup_mismatch"
                                else typed_intent.expected_control_group
                            ),
                            populated=0,
                        )
                    return CgroupV2SubtreeSnapshot(
                        observation=observation,
                        cgroup2_mount_id=1,
                        cgroup2_mount_point_identity=capsule.cgroup_root,
                        started_at=now + timedelta(microseconds=proof_observations * 3 + 1),
                        completed_at=now + timedelta(microseconds=proof_observations * 3 + 2),
                    )

                assert scope_supervisor is not None
                monkeypatch.setattr(
                    product_owner_operation,
                    "observe_cgroup_v2_subtree_snapshot",
                    lambda *_args: snapshot(),
                )
                if final_anchor_change in ("complete", "ambiguous_terminal"):
                    proof_coordinator = ProductOwnerOperationCoordinator(
                        "1",
                        pins,
                        lambda _request, _lock: asyncio.sleep(0, result=evidence),
                        lambda _request, _receipt: asyncio.sleep(0, result=None),
                        generation_source=source,
                    )

                    async def proof_child(port: Any) -> ProcessUseTerminalReply:
                        placement_reply = await port.request_launch(
                            request, lock_source=profile_lock
                        )
                        assert placement_reply.streams is streams
                        assert profile_lock.held
                        terminal = await port.request_resolution(
                            ProcessUseResolutionRequest(
                                request_id=placement_reply.request_id,
                                result_id=placement_reply.result_id,
                                resolution="ABORT",
                            ),
                            session_join=receipt,
                        )
                        assert terminal.resolution == "RESOLVED"
                        assert scope_supervisor is not None
                        assert scope_supervisor._lock is None
                        assert profile_lock.held
                        assert anchor._closed
                        assert stdout_reader is not None and stdout_reader.at_eof()
                        assert stderr_reader is not None and stderr_reader.at_eof()
                        stdout_transport = getattr(stdout_reader, "_transport", None)
                        stderr_transport = getattr(stderr_reader, "_transport", None)
                        assert stdout_transport is not None and stdout_transport.is_closing()
                        assert stderr_transport is not None and stderr_transport.is_closing()
                        return cast(ProcessUseTerminalReply, terminal)

                    result = await proof_coordinator.run_task(
                        operation,
                        task_lock=task_lock,
                        lease=lease,
                        child=proof_child,
                    )
                    assert result.resolution == "RESOLVED"
                    assert proof_observations == 2
                    if final_anchor_change == "ambiguous_terminal":
                        assert stop_calls == [typed_intent.unit_name]
                        assert observation_count == 3
                    assert scope_supervisor._lock is None
                    assert profile_lock.held
                    assert anchor._closed
                    assert proof_coordinator._active_binding is None
                    assert scope_supervisor._process_waited
                    assert scope_supervisor._process_wait_task is not None
                    assert scope_supervisor._process_wait_task.done()
                elif final_anchor_change == "phase_during_output_close":
                    assert scope_supervisor is not None
                    assert stdout_reader is not None and stderr_reader is not None
                    close_output = ProcessScopeSupervisor._close_and_discard_output

                    async def change_phase_after_close(reader: asyncio.StreamReader) -> None:
                        await close_output(reader)
                        source.cancellation.set()

                    scope_supervisor._close_and_discard_output = change_phase_after_close
                    with pytest.raises(
                        ProductRuntimeGenerationError,
                        match="RUNNING phase is inconsistent with its fence",
                    ):
                        await coordinator._settle_and_prove_scope_empty(
                            binding, binding.resolution_request, receipt
                        )
                    assert binding.terminal_reply is None and binding.unresolved
                    assert not binding.scope_empty_proven
                    assert scope_supervisor._output_endpoints_finalized
                    assert scope_supervisor._lock is not None
                    assert profile_lock.held and not anchor._closed
                    assert stdout_reader.at_eof() and stderr_reader.at_eof()
                elif final_anchor_change == "output_timeout":
                    assert scope_supervisor is not None
                    assert stdout_reader is not None and stderr_reader is not None
                    assert scope_supervisor._scope is not None
                    scope_supervisor._scope.settings.kill_wait = 0.01
                    allow_output_close = asyncio.Event()
                    close_output = ProcessScopeSupervisor._close_and_discard_output

                    async def delayed_close(reader: asyncio.StreamReader) -> None:
                        await allow_output_close.wait()
                        await close_output(reader)

                    scope_supervisor._close_and_discard_output = delayed_close
                    with pytest.raises(
                        ProductOwnerOperationError,
                        match="output endpoints did not finalize",
                    ):
                        await coordinator._settle_and_prove_scope_empty(
                            binding, binding.resolution_request, receipt
                        )
                    assert binding.terminal_reply is None and binding.unresolved
                    assert scope_supervisor._lock is not None
                    assert profile_lock.held and not anchor._closed
                    assert scope_supervisor._stdout_finalize_task is not None
                    assert scope_supervisor._stderr_finalize_task is not None
                    assert not scope_supervisor._stdout_finalize_task.done()
                    assert not scope_supervisor._stderr_finalize_task.done()

                    allow_output_close.set()
                    proof = await coordinator._settle_and_prove_scope_empty(
                        binding, binding.resolution_request, receipt
                    )
                    terminal = coordinator._deliver_terminal_reply(
                        binding,
                        ProcessUseTerminalReply(
                            request_id=request.request_id,
                            result_id=placement.result_id,
                            resolution="RESOLVED",
                        ),
                        proof=proof,
                    )
                    assert terminal is not None and binding.terminal_reply is terminal
                    assert stdout_reader.at_eof() and stderr_reader.at_eof()
                    assert scope_supervisor._lock is None
                elif final_anchor_change == "nonempty":
                    with pytest.raises(ProductOwnerOperationError, match="complete empty result"):
                        await coordinator._settle_and_prove_scope_empty(
                            binding, binding.resolution_request, receipt
                        )
                    assert binding.terminal_reply is None and not binding.scope_empty_proven
                    assert scope_supervisor._lock is not None
                    assert profile_lock.held and not anchor._closed
                elif final_anchor_change == "wrong_unit":
                    with pytest.raises(ProductOwnerOperationError, match="terminal unit"):
                        await coordinator._settle_and_prove_scope_empty(
                            binding, binding.resolution_request, receipt
                        )
                    assert binding.terminal_reply is None and not binding.scope_empty_proven
                    assert scope_supervisor._lock is not None
                    assert profile_lock.held and not anchor._closed
                elif final_anchor_change == "cgroup_mismatch":
                    with pytest.raises(ProductOwnerOperationError, match="exact cgroup subtree"):
                        await coordinator._settle_and_prove_scope_empty(
                            binding, binding.resolution_request, receipt
                        )
                    assert binding.terminal_reply is None and not binding.scope_empty_proven
                    assert scope_supervisor._lock is not None
                    assert profile_lock.held and not anchor._closed
                else:
                    owner_task = asyncio.current_task()
                    assert owner_task is not None
                    cancel_owner = asyncio.create_task(
                        _cancel_when_proof_starts(owner_task, proof_waiting)
                    )
                    with pytest.raises(asyncio.CancelledError):
                        await coordinator._settle_and_prove_scope_empty(
                            binding, binding.resolution_request, receipt
                        )
                    await cancel_owner
                    assert binding.terminal_reply is None and not binding.scope_empty_proven
                    assert scope_supervisor._lock is not None
                    assert profile_lock.held and not anchor._closed
                    proof = await coordinator._settle_and_prove_scope_empty(
                        binding, binding.resolution_request, receipt
                    )
                    cancel_result = coordinator._deliver_terminal_reply(
                        binding,
                        ProcessUseTerminalReply(
                            request_id=request.request_id,
                            result_id=placement.result_id,
                            resolution="RESOLVED",
                        ),
                        proof=proof,
                    )
                    assert cancel_result is not None and binding.terminal_reply == cancel_result
                    assert proof_observations == 3
                    assert scope_supervisor._lock is None
                    assert profile_lock.held and anchor._closed
            elif final_anchor_change == "race_absent":
                first_no_stop = await coordinator.stop_active_exact_unit()
                assert getattr(first_no_stop, "status", None) == "NO_STOP"
                assert stop_calls == []
                assert not binding.stop_attempted
            elif final_anchor_change == "ambiguous_changed":
                with pytest.raises(ExactUnitObservationError, match="terminal unit"):
                    await coordinator.stop_active_exact_unit()
                assert stop_calls == [typed_intent.unit_name]
                assert observation_count == 3
                assert binding.stop_attempted
                assert binding.unresolved and not binding.scope_empty_proven
            elif final_anchor_change != "none":
                with pytest.raises(ProductOwnerOperationError, match="authority revalidation"):
                    await coordinator.stop_active_exact_unit()
                assert stop_calls == []
                assert binding.unresolved and not binding.stop_attempted
            else:
                with pytest.raises(RuntimeError, match="ambiguous exact stop"):
                    await coordinator.stop_active_exact_unit()
                assert stop_calls == [typed_intent.unit_name]
                assert binding.stop_attempted
            if final_anchor_change not in (
                "complete",
                "ambiguous_terminal",
                "phase_during_output_close",
                "output_timeout",
                "nonempty",
                "wrong_unit",
                "cgroup_mismatch",
                "cancel",
            ):
                assert observation_count == (3 if final_anchor_change == "ambiguous_changed" else 2)
                assert binding.unresolved
                assert binding.manager_anchor is anchor
                assert (
                    coordinator._deliver_terminal_reply(
                        binding,
                        ProcessUseTerminalReply(
                            request_id=request.request_id,
                            result_id=placement.result_id,
                            resolution="RESOLVED",
                        ),
                    )
                    is None
                )
                assert binding.terminal_reply is None and binding.unresolved
                if final_anchor_change == "race_absent":
                    repeated = await coordinator.stop_active_exact_unit()
                    assert getattr(repeated, "status", None) == "NO_STOP"
                else:
                    with pytest.raises(ProductOwnerOperationError):
                        await coordinator.stop_active_exact_unit()

            stop = RuntimeCommand(
                command_id="command.stop.unverified-source",
                runtime_id=RUNTIME,
                actor_ref="user.owner",
                operation="STOP",
                target_generation=1,
                requested_at=now,
                deadline=now + timedelta(hours=1),
            )
            _apply_control(resources.control, RegisterCommand(command=stop))
            _apply_control(
                resources.control,
                BeginStop(command_id=stop.command_id, owner_identity=identity),
            )
            await gate.close_admission("1")
            with pytest.raises(ProductRuntimeGenerationError, match="STOPPING authority"):
                source.validate(binding, for_launch=False)
            source._mark_stop_verified(stop.command_id)
            source.cancellation.set()
            source.validate(binding, for_launch=False)
            _apply_control(
                resources.control,
                RequireRecovery(owner_identity=identity, reason="test recovery fence"),
            )
            with pytest.raises(ProductRuntimeGenerationError, match="recovery transition"):
                source.validate(binding, for_launch=False)
            source._mark_recovery_verified()
            source.validate(binding, for_launch=False)
        gate.release(lease)
    finally:
        if profile_lock is not None:
            profile_lock.release()
        owner_lock.close()


@pytest.mark.asyncio
async def test_begin_stop_refusal_keeps_cancellation_unset_and_fences_dispatch(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    _register_stop(resources.control)

    def refuse_begin_stop(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        if isinstance(request.operation, BeginStop):
            raise OSError("simulated refusal before durable STOP")
        raise AssertionError("unexpected control write")

    monkeypatch.setattr(resources.control, "apply", refuse_begin_stop)

    with pytest.raises(OSError, match="simulated refusal"):
        await generation.stop("command.stop")

    assert not generation.stop_committed
    assert not generation.cancellation.is_set()
    assert generation.process_use_gate.admission_closed
    assert generation.recovery_failure is not None
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    sent = False

    async def submit() -> object:
        nonlocal sent
        sent = True
        return None

    result, marked = await _handoff(generation, submit)
    assert result.status == "NOT_STARTED"
    assert marked == []
    assert not sent
    assert not hasattr(generation, "confirm_stopped")


@pytest.mark.asyncio
async def test_invalid_stop_does_not_close_process_use_admission(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
) -> None:
    _, _, _, _, generation = running_generation
    with pytest.raises(ProductRuntimeGenerationError, match="not pending"):
        await generation.stop("command.missing")
    assert not generation.process_use_gate.admission_closed
    lease = await generation.process_use_gate.acquire_if_open(generation.generation)
    assert lease is not None
    generation.process_use_gate.release(lease)


@pytest.mark.asyncio
async def test_manifest_replacement_durably_requires_recovery_before_next_send(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
) -> None:
    root, resources, _, _, generation = running_generation
    manifest = root / "product-runtime.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    sent = False

    async def submit() -> object:
        nonlocal sent
        sent = True
        return None

    result, marked = await _handoff(generation, submit)
    head = resources.control.get_head()
    assert result.status == "NOT_STARTED"
    assert marked == []
    assert not sent
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert generation.process_use_gate.admission_closed
    assert generation.cancellation.is_set()
    assert not generation.stop_committed


@pytest.mark.asyncio
async def test_provider_config_change_fences_and_owner_loop_awaits_cancelled_work(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, resources, _, _, generation = running_generation
    visit_started = asyncio.Event()
    check_provider_config = asyncio.Event()
    release_active = asyncio.Event()
    config_check_result: list[bool] = []

    class WaitingScheduler:
        def __init__(
            self,
            *_args: object,
            owner_is_active: Callable[[], Awaitable[bool]],
            **_kwargs: object,
        ) -> None:
            self._owner_is_active = owner_is_active

        async def run_one(
            self,
            _now: datetime,
            *,
            cancellation: asyncio.Event | None = None,
            owner_task_visit: object = None,
        ) -> object:
            assert cancellation is not None
            visit_started.set()
            await check_provider_config.wait()
            config_check_result.append(await self._owner_is_active())
            await cancellation.wait()
            await release_active.wait()
            return type("Turn", (), {"status": "FENCED"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", WaitingScheduler)
    owner_loop = product_owner.ProductRuntimeOwnerLoop(
        generation,
        poll_interval_seconds=0.01,
        drain_timeout_seconds=1,
    )
    owner_task = asyncio.create_task(owner_loop.run_until_stopped())
    await asyncio.wait_for(visit_started.wait(), timeout=1)
    _write_provider_runtime_config(root)
    check_provider_config.set()
    try:
        await asyncio.wait_for(generation.cancellation.wait(), timeout=1)
        head = resources.control.get_head()
        assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
        assert config_check_result == [False]
        assert generation.process_use_gate.admission_closed
        assert not owner_task.done()
        assert not generation.stop_committed
    finally:
        release_active.set()
    result = await asyncio.wait_for(owner_task, timeout=1)
    assert result.status == "UNKNOWN"
    final_head = resources.control.get_head()
    assert final_head.owner is not None and final_head.owner.state == "RECOVERY_REQUIRED"


@pytest.mark.asyncio
async def test_failed_recovery_write_cannot_later_stop_or_acknowledge(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, resources, _, _, generation = running_generation
    _register_stop(resources.control)
    manifest = root / "product-runtime.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    original_apply = resources.control.apply

    def fail_recovery(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        if isinstance(request.operation, RequireRecovery):
            raise OSError("simulated control write failure")
        return original_apply(request)

    monkeypatch.setattr(resources.control, "apply", fail_recovery)

    async def submit() -> object:
        raise AssertionError("fenced generation must not submit")

    result, marked = await _handoff(generation, submit)
    assert result.status == "NOT_STARTED"
    assert marked == []
    assert generation.recovery_failure is not None
    assert generation.cancellation.is_set()
    with pytest.raises(ProductRuntimeGenerationError):
        await generation.stop("command.stop")
    failed_head = resources.control.get_head()
    assert failed_head.owner is not None and failed_head.owner.state == "RUNNING"
    assert not generation.stop_committed


@pytest.mark.asyncio
@pytest.mark.parametrize("uncertainty", ["resource", "control", "lock"])
async def test_resource_control_and_lock_uncertainty_fail_closed(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    uncertainty: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, lease, _, generation = running_generation
    if uncertainty == "resource":
        original = resources.paths.configuration
        replacement = original.with_name("configuration.replacement")
        replacement.write_bytes(original.read_bytes())
        replacement.chmod(0o600)
        os.replace(replacement, original)
    elif uncertainty == "control":
        monkeypatch.setattr(
            resources.control,
            "get_head",
            lambda: (_ for _ in ()).throw(OSError("simulated control read failure")),
        )
    else:
        lease.close()
    sent = False

    async def submit() -> object:
        nonlocal sent
        sent = True
        return None

    result, marked = await _handoff(generation, submit)
    assert result.status == "NOT_STARTED"
    assert marked == []
    assert not sent
    assert generation.recovery_failure is not None
    assert generation.cancellation.is_set()


@pytest.mark.asyncio
async def test_owner_loop_stops_before_visiting_when_stop_is_already_pending(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    _register_stop(resources.control)
    calls = 0

    class NeverVisitScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            nonlocal calls
            calls += 1
            raise AssertionError("pending STOP must be handled before a visit")

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", NeverVisitScheduler)
    result = await product_owner.ProductRuntimeOwnerLoop(
        generation, poll_interval_seconds=0.01
    ).run_until_stopped()
    assert result.status == "STOPPED"
    assert result.stop_command_id == "command.stop"
    assert calls == 0
    head = resources.control.get_head()
    stop = resources.control.get_command("command.stop")
    assert head.owner is not None and head.owner.state == "STOPPED"
    assert stop is not None and stop.outcome == "SUCCEEDED"
    contender = LocalOwnerLock(generation.resources.paths.state_root, existing_only=True)
    with pytest.raises(LocalOwnerLockContended):
        contender.acquire()


@pytest.mark.asyncio
async def test_owner_loop_cancels_and_drains_active_visit_before_confirm_stop(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    visit_started = asyncio.Event()
    visit_drained = asyncio.Event()

    class WaitingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.calls = 0

        async def run_one(
            self,
            _now: datetime,
            *,
            cancellation: asyncio.Event | None = None,
            owner_task_visit: object = None,
        ) -> object:
            self.calls += 1
            assert cancellation is not None
            visit_started.set()
            await cancellation.wait()
            visit_drained.set()
            return type("Turn", (), {"status": "STOPPED"})()

    scheduler: WaitingScheduler | None = None

    def make_scheduler(*args: object, **kwargs: object) -> WaitingScheduler:
        nonlocal scheduler
        scheduler = WaitingScheduler(*args, **kwargs)
        return scheduler

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", make_scheduler)
    original_apply = resources.control.apply

    def verify_drain_before_confirm(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        if request.operation.operation == "CONFIRM_STOP":
            assert visit_drained.is_set()
        return original_apply(request)

    monkeypatch.setattr(resources.control, "apply", verify_drain_before_confirm)
    owner_loop = product_owner.ProductRuntimeOwnerLoop(generation, poll_interval_seconds=0.01)
    task = asyncio.create_task(owner_loop.run_until_stopped())
    await asyncio.wait_for(visit_started.wait(), timeout=2)
    _register_stop(resources.control)
    result = await asyncio.wait_for(task, timeout=2)
    assert result.status == "STOPPED"
    assert scheduler is not None and scheduler.calls == 1
    assert visit_drained.is_set()
    assert generation.cancellation.is_set()
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "STOPPED"


@pytest.mark.asyncio
async def test_generation_rejects_a_competing_owner_loop_without_side_effects(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    visit_started = asyncio.Event()
    visit_drained = asyncio.Event()
    run_calls = 0
    confirm_calls = 0

    class WaitingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(
            self,
            _now: datetime,
            *,
            cancellation: asyncio.Event | None = None,
            owner_task_visit: object = None,
        ) -> object:
            nonlocal run_calls
            run_calls += 1
            assert cancellation is not None
            visit_started.set()
            await cancellation.wait()
            visit_drained.set()
            return type("Turn", (), {"status": "STOPPED"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", WaitingScheduler)
    original_apply = resources.control.apply

    def count_confirm(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        nonlocal confirm_calls
        if request.operation.operation == "CONFIRM_STOP":
            confirm_calls += 1
        return original_apply(request)

    monkeypatch.setattr(resources.control, "apply", count_confirm)
    active_loop = product_owner.ProductRuntimeOwnerLoop(generation, poll_interval_seconds=0.01)
    competing_loop = product_owner.ProductRuntimeOwnerLoop(generation, poll_interval_seconds=0.01)
    active_task = asyncio.create_task(active_loop.run_until_stopped())
    await asyncio.wait_for(visit_started.wait(), timeout=2)

    with pytest.raises(product_owner.ProductRuntimeOwnerLoopError):
        await competing_loop.run_until_stopped()
    with pytest.raises(product_owner.ProductRuntimeOwnerLoopError):
        await active_loop.run_until_stopped()
    head = resources.control.get_head()
    assert run_calls == 1
    assert confirm_calls == 0
    assert not generation.cancellation.is_set()
    assert head.owner is not None and head.owner.state == "RUNNING"

    _register_stop(resources.control)
    result = await asyncio.wait_for(active_task, timeout=2)
    assert result.status == "STOPPED"
    assert visit_drained.is_set()
    assert run_calls == 1
    assert confirm_calls == 1


@pytest.mark.asyncio
async def test_owner_loop_delays_between_fast_empty_visits(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    run_calls = 0

    class FastEmptyScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            nonlocal run_calls
            run_calls += 1
            return type("Turn", (), {"status": "IDLE"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", FastEmptyScheduler)
    owner_task = asyncio.create_task(
        product_owner.ProductRuntimeOwnerLoop(
            generation, poll_interval_seconds=0.05
        ).run_until_stopped()
    )
    await asyncio.sleep(0.27)
    _register_stop(resources.control)
    result = await asyncio.wait_for(owner_task, timeout=2)
    assert result.status == "STOPPED"
    assert 4 <= run_calls <= 8


@pytest.mark.asyncio
async def test_owner_loop_retries_scheduler_visit_after_runner_busy(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    second_visit_started = asyncio.Event()
    release_second_visit = asyncio.Event()

    class BusyOnceScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.calls = 0

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            self.calls += 1
            if self.calls == 1:
                raise RunnerBusy("another runner call owns this Task")
            second_visit_started.set()
            await release_second_visit.wait()
            return ProductSchedulerTurn(status="IDLE")

    scheduler: BusyOnceScheduler | None = None

    def make_scheduler(*args: object, **kwargs: object) -> BusyOnceScheduler:
        nonlocal scheduler
        scheduler = BusyOnceScheduler(*args, **kwargs)
        return scheduler

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", make_scheduler)
    owner_task = asyncio.create_task(
        product_owner.ProductRuntimeOwnerLoop(
            generation, poll_interval_seconds=0.01
        ).run_until_stopped()
    )
    await asyncio.wait_for(second_visit_started.wait(), timeout=2)
    _register_stop(resources.control)
    release_second_visit.set()
    result = await asyncio.wait_for(owner_task, timeout=2)

    assert result.status == "STOPPED"
    assert result.stop_command_id == "command.stop"
    assert scheduler is not None and scheduler.calls == 2
    head = resources.control.get_head()
    stop = resources.control.get_command("command.stop")
    assert head.owner is not None and head.owner.state == "STOPPED"
    assert stop is not None and stop.outcome == "SUCCEEDED"


def test_owner_loop_scans_bounded_pages_and_restarts_cursor_from_first_page(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    now = datetime.now(UTC)
    for index in range(260):
        _apply_control(
            resources.control,
            RegisterCommand(
                command=RuntimeCommand(
                    command_id=f"command.history.{index:03d}",
                    runtime_id=RUNTIME,
                    actor_ref="user.owner",
                    operation="START",
                    target_generation=0,
                    requested_at=now,
                    deadline=now + timedelta(hours=1),
                )
            ),
        )

    wrong_generation = RuntimeCommand(
        command_id="command.stop.other-generation",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=2,
        requested_at=now,
        deadline=now + timedelta(hours=1),
    )
    _apply_control(resources.control, RegisterCommand(command=wrong_generation))

    first = product_owner.ProductRuntimeOwnerLoop(generation)
    stop_id, caught_up = first._scan_commands()
    assert stop_id is None and not caught_up
    assert first._cursor is not None
    stop_id, caught_up = first._scan_commands()
    assert stop_id is None and caught_up

    observed: list[object] = []
    original = resources.control.list_commands

    def record_cursor(
        *, after: RuntimeControlCommandCursor | None = None, limit: int = 64
    ) -> RuntimeControlCommandPage:
        observed.append(after)
        return original(after=after, limit=limit)

    monkeypatch.setattr(resources.control, "list_commands", record_cursor)
    restarted = product_owner.ProductRuntimeOwnerLoop(generation)
    stop_id, caught_up = restarted._scan_commands()
    assert stop_id is None and not caught_up
    assert len(observed) == 4
    assert observed[0] is None


@pytest.mark.asyncio
async def test_owner_loop_page_failure_requires_recovery_without_false_stop(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    monkeypatch.setattr(
        resources.control,
        "list_commands",
        lambda **_kwargs: (_ for _ in ()).throw(OSError("injected page failure")),
    )
    result = await product_owner.ProductRuntimeOwnerLoop(generation).run_until_stopped()
    head = resources.control.get_head()
    assert result.status == "UNKNOWN"
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert generation.cancellation.is_set()


@pytest.mark.asyncio
async def test_owner_turn_reconciles_one_project_before_scheduler_and_rotates_fairly(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, _, _, generation = running_generation
    events: list[str] = []

    class RecordingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            events.append("scheduler")
            return type("Turn", (), {"status": "IDLE"})()

    class Reconciler:
        def __init__(self, project_id: str, outcomes: list[str]) -> None:
            self.project_id = project_id
            self.outcomes = outcomes

        async def reconcile_one(self) -> object:
            events.append(f"queue.{self.project_id}")
            return type("Outcome", (), {"status": self.outcomes.pop(0)})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", RecordingScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(generation)
    owner._submission_reconcilers = (
        Reconciler(PROJECTS[0], ["RECONCILED", "IDLE"]),
        Reconciler(PROJECTS[1], ["RECONCILED", "IDLE"]),
    )  # type: ignore[assignment]

    first = await owner._run_owner_turn()
    assert first.status == "RECONCILED"
    assert events == [f"queue.{PROJECTS[0]}"]

    second = await owner._run_owner_turn()
    assert second.status == "RECONCILED"
    assert events == [f"queue.{PROJECTS[0]}", f"queue.{PROJECTS[1]}"]

    third = await owner._run_owner_turn()
    assert third.status == "IDLE"
    assert events[-3:] == [f"queue.{PROJECTS[0]}", f"queue.{PROJECTS[1]}", "scheduler"]


@pytest.mark.asyncio
async def test_owner_turn_alternates_submission_and_resume_queues_before_scheduler(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, _, _, generation = running_generation
    events: list[str] = []

    class RecordingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            events.append("scheduler")
            return type("Turn", (), {"status": "IDLE"})()

    class SubmissionQueue:
        async def reconcile_one(self) -> object:
            events.append("submission")
            return type("Outcome", (), {"status": "RECONCILED"})()

    class ResumeQueue:
        async def deliver_one(self) -> object:
            events.append("resume")
            return type("Outcome", (), {"status": "DELIVERED"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", RecordingScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(generation)
    owner._submission_reconcilers = (SubmissionQueue(),)  # type: ignore[assignment]
    owner._resume_reconcilers = (ResumeQueue(),)  # type: ignore[assignment]

    first = await owner._run_owner_turn()
    second = await owner._run_owner_turn()

    assert first.status == "RECONCILED"
    assert second.status == "DELIVERED"
    assert events == ["submission", "resume"]

    class IdleSubmissionQueue:
        async def reconcile_one(self) -> object:
            events.append("submission.idle")
            return type("Outcome", (), {"status": "IDLE"})()

    class IdleResumeQueue:
        async def deliver_one(self) -> object:
            events.append("resume.idle")
            return type("Outcome", (), {"status": "IDLE"})()

    owner._submission_reconcilers = (IdleSubmissionQueue(),)  # type: ignore[assignment]
    owner._resume_reconcilers = (IdleResumeQueue(),)  # type: ignore[assignment]
    await owner._run_owner_turn()

    assert events[-3:] == ["submission.idle", "resume.idle", "scheduler"]


@pytest.mark.asyncio
async def test_owner_turn_keeps_scheduler_idle_while_resume_queue_scan_is_incomplete(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, _, _, generation = running_generation
    scheduler_calls = 0

    class RecordingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            nonlocal scheduler_calls
            scheduler_calls += 1
            return type("Turn", (), {"status": "IDLE"})()

    class IdleSubmissionQueue:
        async def reconcile_one(self) -> object:
            return type("Outcome", (), {"status": "IDLE"})()

    class ScanningResumeQueue:
        async def deliver_one(self) -> object:
            return type("Outcome", (), {"status": "SCANNING"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", RecordingScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(generation)
    owner._submission_reconcilers = (IdleSubmissionQueue(),)  # type: ignore[assignment]
    owner._resume_reconcilers = (ScanningResumeQueue(),)  # type: ignore[assignment]

    turn = await owner._run_owner_turn()

    assert turn.status == "SCANNING"
    assert scheduler_calls == 0


@pytest.mark.asyncio
async def test_owner_turn_fences_before_queue_read_when_manifest_is_invalidated(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, resources, _, _, generation = running_generation
    project_id = PROJECTS[0]
    snapshot_id = "snapshot.owner-inactive-fence"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.fake",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.owner-inactive-fence",
            revision=1,
            text="Offline owner admission test.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )
    request = ProductTaskSubmissionRequest(
        project_id=project_id,
        client_request_id="request.owner-inactive-fence",
        expected_project_revision=1,
        goal="Ensure a fenced owner does not reconcile queued work.",
        acceptance_criteria=("No queue read or Task write follows failed owner validation.",),
    )
    registered = resources.submissions.register(
        request.canonical_request_json.encode("ascii"), snapshot_id
    )
    queue_reads = 0
    original_list_queued = resources.submissions.list_queued

    def count_queue_reads(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal queue_reads
        queue_reads += 1
        return original_list_queued(*_args, **_kwargs)

    monkeypatch.setattr(resources.submissions, "list_queued", count_queue_reads)
    scheduler_calls = 0

    class RecordingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            nonlocal scheduler_calls
            scheduler_calls += 1
            return type("Turn", (), {"status": "IDLE"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", RecordingScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(generation)
    manifest = root / "product-runtime.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")

    turn = await owner._run_owner_turn()

    assert turn.status == "FENCED"
    assert queue_reads == 0
    assert scheduler_calls == 0
    assert (
        resources.tasks.get_task(TaskKey(project_id=project_id, task_id=registered.receipt.task_id))
        is None
    )
    assert (
        resources.execution.get_run_bundle(
            RunScope(project_id=project_id, task_id=registered.receipt.task_id, run_id="run.1")
        )
        is None
    )
    delivery = resources.submissions.get_by_task(project_id, registered.receipt.task_id)
    assert delivery is not None and delivery.receipt.delivery_state == "QUEUED"
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert generation.cancellation.is_set()


@pytest.mark.asyncio
async def test_owner_stop_waits_for_in_flight_submission_reconciliation(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    reconcile_started = asyncio.Event()
    reconcile_drained = asyncio.Event()
    release_reconcile = asyncio.Event()

    class BlockingReconciler:
        async def reconcile_one(self) -> object:
            reconcile_started.set()
            await release_reconcile.wait()
            reconcile_drained.set()
            return type("Outcome", (), {"status": "RECONCILED"})()

    class NeverVisitScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError("scheduler must not run in a reconciliation turn")

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", NeverVisitScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(
        generation, poll_interval_seconds=0.01, drain_timeout_seconds=1
    )
    owner._submission_reconcilers = (BlockingReconciler(),)  # type: ignore[assignment]
    original_apply = resources.control.apply

    def verify_drain(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        if request.operation.operation == "CONFIRM_STOP":
            assert reconcile_drained.is_set()
        return original_apply(request)

    monkeypatch.setattr(resources.control, "apply", verify_drain)
    task = asyncio.create_task(owner.run_until_stopped())
    await asyncio.wait_for(reconcile_started.wait(), timeout=2)
    _register_stop(resources.control)
    await asyncio.sleep(0.03)
    assert not task.done()
    assert not reconcile_drained.is_set()
    release_reconcile.set()
    result = await asyncio.wait_for(task, timeout=2)
    assert result.status == "STOPPED"
    assert reconcile_drained.is_set()


@pytest.mark.parametrize("resume_status", ["DELIVERED", "RECOVERY_PARKED"])
@pytest.mark.asyncio
async def test_owner_stop_confirms_after_completed_resume_delivery(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
    resume_status: str,
) -> None:
    _, resources, _, _, generation = running_generation

    class IdleSubmissionQueue:
        async def reconcile_one(self) -> object:
            return type("Outcome", (), {"status": "IDLE"})()

    class ResumeQueue:
        async def deliver_one(self) -> object:
            _register_stop(resources.control)
            return type("Outcome", (), {"status": resume_status})()

    class NeverVisitScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError("scheduler must not run after resume delivery")

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", NeverVisitScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(
        generation, poll_interval_seconds=0.01, drain_timeout_seconds=1
    )
    owner._submission_reconcilers = (IdleSubmissionQueue(),)  # type: ignore[assignment]
    owner._resume_reconcilers = (ResumeQueue(),)  # type: ignore[assignment]

    result = await asyncio.wait_for(owner.run_until_stopped(), timeout=2)

    assert result.status == "STOPPED"


class _BusySubmissionQueue:
    """Raise the real wrapper chain for a busy Task store, then reconcile, then idle."""

    def __init__(self, busy_failures: int | None, on_reconciled: Callable[[], None]) -> None:
        self.busy_failures = busy_failures
        self.on_reconciled = on_reconciled
        self.calls = 0
        self.reconciled = 0

    async def reconcile_one(self) -> object:
        from agent_harness.runtime.product_submission_reconciliation import (
            ProductSubmissionReconciliationError,
        )
        from agent_harness.state.interfaces import StorageUnavailable

        self.calls += 1
        if self.busy_failures is None or self.calls <= self.busy_failures:
            raise ProductSubmissionReconciliationError(
                "runner_submit", "StorageUnavailable"
            ) from StorageUnavailable("Task database is busy or unavailable")
        if self.reconciled == 0:
            self.reconciled = 1
            self.on_reconciled()
            return type("Outcome", (), {"status": "RECONCILED"})()
        return type("Outcome", (), {"status": "IDLE"})()


@pytest.mark.asyncio
async def test_owner_retries_busy_submission_reconciliation_on_a_later_visit(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation

    class IdleScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(self, *_args: object, **_kwargs: object) -> object:
            return type("Turn", (), {"status": "IDLE"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", IdleScheduler)
    owner = product_owner.ProductRuntimeOwnerLoop(generation, poll_interval_seconds=0.01)
    queue = _BusySubmissionQueue(1, lambda: _register_stop(resources.control))
    owner._submission_reconcilers = (queue,)  # type: ignore[assignment]

    result = await asyncio.wait_for(owner.run_until_stopped(), timeout=5)

    assert result.status == "STOPPED"
    assert queue.calls >= 2 and queue.reconciled == 1
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "STOPPED"


@pytest.mark.asyncio
async def test_owner_fails_closed_after_repeated_busy_submission_reconciliation(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    monkeypatch.setattr(product_owner, "_MAX_BUSY_BACKOFF", 0.02)
    owner = product_owner.ProductRuntimeOwnerLoop(generation, poll_interval_seconds=0.01)
    queue = _BusySubmissionQueue(None, lambda: None)
    owner._submission_reconcilers = (queue,)  # type: ignore[assignment]

    result = await asyncio.wait_for(owner.run_until_stopped(), timeout=5)

    assert result.status == "UNKNOWN"
    assert queue.calls == product_owner._MAX_BUSY_RETRIES
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"


@pytest.mark.asyncio
async def test_owner_loop_cancellation_waits_for_active_visit_to_drain(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    visit_started = asyncio.Event()
    visit_drained = asyncio.Event()

    class WaitingScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(
            self,
            _now: datetime,
            *,
            cancellation: asyncio.Event | None = None,
            owner_task_visit: object = None,
        ) -> object:
            assert cancellation is not None
            visit_started.set()
            await cancellation.wait()
            await asyncio.sleep(0)
            visit_drained.set()
            return type("Turn", (), {"status": "STOPPED"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", WaitingScheduler)
    task = asyncio.create_task(
        product_owner.ProductRuntimeOwnerLoop(
            generation, poll_interval_seconds=0.01
        ).run_until_stopped()
    )
    await asyncio.wait_for(visit_started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)
    assert visit_drained.is_set()
    assert generation.cancellation.is_set()
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"


@pytest.mark.asyncio
async def test_owner_loop_deadline_latches_recovery_and_retains_lock_until_drain(
    running_generation: tuple[
        Path,
        ProductRuntimeResources,
        LocalOwnerLock,
        RuntimeOwnerIdentity,
        ProductRuntimeGeneration,
    ],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, resources, _, _, generation = running_generation
    visit_started = asyncio.Event()
    release_visit = asyncio.Event()

    class SlowDrainScheduler:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        async def run_one(
            self,
            _now: datetime,
            *,
            cancellation: asyncio.Event | None = None,
            owner_task_visit: object = None,
        ) -> object:
            assert cancellation is not None
            visit_started.set()
            await release_visit.wait()
            return type("Turn", (), {"status": "STOPPED"})()

    monkeypatch.setattr(product_owner, "ProductRuntimeScheduler", SlowDrainScheduler)
    original_apply = resources.control.apply
    confirm_attempts = 0

    def reject_any_false_confirm(request: RuntimeControlWriteRequest) -> RuntimeControlReceipt:
        nonlocal confirm_attempts
        if request.operation.operation == "CONFIRM_STOP":
            confirm_attempts += 1
        return original_apply(request)

    monkeypatch.setattr(resources.control, "apply", reject_any_false_confirm)
    task = asyncio.create_task(
        product_owner.ProductRuntimeOwnerLoop(
            generation,
            poll_interval_seconds=0.01,
            drain_timeout_seconds=0.05,
        ).run_until_stopped()
    )
    await asyncio.wait_for(visit_started.wait(), timeout=2)
    _register_stop(resources.control)
    await asyncio.sleep(0.15)
    assert not task.done()
    head = resources.control.get_head()
    assert head.owner is not None and head.owner.state == "RECOVERY_REQUIRED"
    assert generation.cancellation.is_set()
    assert confirm_attempts == 0
    contender = LocalOwnerLock(generation.resources.paths.state_root, existing_only=True)
    with pytest.raises(LocalOwnerLockContended):
        contender.acquire()

    release_visit.set()
    result = await asyncio.wait_for(task, timeout=2)
    assert result.status == "UNKNOWN"
    assert confirm_attempts == 0
    final_head = resources.control.get_head()
    assert final_head.owner is not None and final_head.owner.state == "RECOVERY_REQUIRED"


def test_product_runtime_child_process_reaches_ready_and_durable_stopped(
    tmp_path: Path,
) -> None:
    root, start = _startup_root(tmp_path, command_id="command.start.subprocess")
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    now = datetime.now(UTC)
    wrong_generation_stop = RuntimeCommand(
        command_id="command.stop.wrong-generation",
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation="STOP",
        target_generation=2,
        requested_at=now,
        deadline=now + timedelta(minutes=2),
    )
    _apply_control(control, RegisterCommand(command=wrong_generation_stop))

    repository_root = Path(__file__).resolve().parents[2]
    child_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(repository_root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    launch_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding(
        start_command_id=start.command_id
    )
    binding_args = _launch_binding_arguments(launch_binding)
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "agent_harness.runtime.product_owner_process",
            "--state-root",
            str(root),
            "--runtime-id",
            RUNTIME,
            "--start-command-id",
            start.command_id,
            *binding_args,
        ],
        cwd=repository_root,
        env=child_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15
        ready = False
        while time.monotonic() < deadline:
            head = control.get_head()
            if head.owner is not None and head.owner.state == "RUNNING":
                ready = True
                break
            if process.poll() is not None:
                stdout, stderr = process.communicate(timeout=1)
                pytest.fail(
                    f"child exited before READY with code {process.returncode}: "
                    f"stdout={stdout!r}, stderr={stderr!r}"
                )
            time.sleep(0.02)
        assert ready
        head = control.get_head()
        assert head.owner is not None and head.owner.state == "RUNNING"
        start_record = control.get_command(start.command_id)
        assert start_record is not None and start_record.outcome == "SUCCEEDED"
        contender = LocalOwnerLock(root, existing_only=True)
        with pytest.raises(LocalOwnerLockContended):
            contender.acquire()

        _register_stop(control, "command.stop.subprocess")
        return_code = process.wait(timeout=15)
        stdout, stderr = process.communicate(timeout=1)
        assert return_code == 0, f"stdout={stdout!r}, stderr={stderr!r}"
        assert stdout == ""
        assert stderr == ""

        head = control.get_head()
        stop = control.get_command("command.stop.subprocess")
        ignored_stop = control.get_command(wrong_generation_stop.command_id)
        assert head.owner is not None and head.owner.state == "STOPPED"
        assert head.stop_command is None
        assert stop is not None and stop.outcome == "SUCCEEDED"
        assert stop.runtime_state == "STOPPED"
        assert ignored_stop is not None and ignored_stop.outcome == "PENDING"

        released = LocalOwnerLock(root, existing_only=True).acquire()
        released.close()
    finally:
        if process.poll() is None:
            try:
                head = control.get_head()
                if head.owner is not None and head.owner.state == "RUNNING":
                    _register_stop(control, "command.stop.subprocess.cleanup")
                process.wait(timeout=5)
            except Exception:
                # Test-only fallback prevents a failed fixture from leaking a child process.
                process.kill()
                process.communicate(timeout=5)


def test_product_runtime_child_startup_refusal_is_sanitized_and_read_only(
    tmp_path: Path,
) -> None:
    root, _start = _startup_root(tmp_path, command_id="command.start.subprocess.failure")
    control = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH"
    )
    before = control.get_head()
    repository_root = Path(__file__).resolve().parents[2]
    child_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(repository_root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    launch_binding = ProductRuntimeCommandService(root, RUNTIME).pin_launch_binding(
        start_command_id=_start.command_id
    )
    binding_args = _launch_binding_arguments(launch_binding)
    import_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import agent_harness.runtime.product_owner_process",
        ],
        cwd=repository_root,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert import_result.returncode == 0
    assert import_result.stdout == ""
    assert import_result.stderr == ""
    assert control.get_head() == before

    help_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_harness.runtime.product_owner_process",
            "--help",
        ],
        cwd=repository_root,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert help_result.returncode == 2
    assert "Traceback" not in help_result.stderr
    assert control.get_head() == before

    duplicate_option_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_harness.runtime.product_owner_process",
            "--state-root",
            str(root),
            "--state-root",
            str(root),
            "--runtime-id",
            RUNTIME,
            "--start-command-id",
            "command.start.missing",
            *binding_args,
        ],
        cwd=repository_root,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert duplicate_option_result.returncode == 2
    assert "exactly once" in duplicate_option_result.stderr
    assert "Traceback" not in duplicate_option_result.stderr
    assert control.get_head() == before

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "agent_harness.runtime.product_owner_process",
            "--state-root",
            str(root),
            "--runtime-id",
            RUNTIME,
            "--start-command-id",
            "command.start.missing",
            *binding_args,
        ],
        cwd=repository_root,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    after = control.get_head()
    assert result.returncode == 2
    assert result.stdout == ""
    # The child adds a bounded "Type: message" chain before its fixed line, never a traceback.
    lines = result.stderr.splitlines()
    assert lines[-1] == "Product Runtime child did not reach a verified STOPPED state"
    assert "Traceback" not in result.stderr
    assert lines[:-1] and all(": " in line and len(line) <= 300 for line in lines[:-1])
    assert after == before
    released = LocalOwnerLock(root, existing_only=True).acquire()
    released.close()


def _runtime_command(
    command_id: str,
    operation: Literal["START", "STOP"],
    target_generation: int,
    *,
    seconds: int = 20,
) -> RuntimeCommand:
    now = datetime.now(UTC)
    return RuntimeCommand(
        command_id=command_id,
        runtime_id=RUNTIME,
        actor_ref="user.owner",
        operation=operation,
        target_generation=target_generation,
        requested_at=now,
        deadline=now + timedelta(seconds=seconds),
    )


class _ResourceDigestArguments(TypedDict):
    runtime_id: str
    project_ids: tuple[str, ...]
    root_identity: tuple[int, int]
    manifest_identity: tuple[int, int, str]
    database_identities: dict[str, tuple[int, int]]
    owner_lock_identity: tuple[int, int, int, int]
    directory_identities: dict[str, tuple[int, int, int, int]]


def _resource_digest(
    arguments: _ResourceDigestArguments,
    *,
    runtime_id: str | None = None,
    project_ids: tuple[str, ...] | None = None,
    root_identity: tuple[int, int] | None = None,
    manifest_identity: tuple[int, int, str] | None = None,
    database_identities: dict[str, tuple[int, int]] | None = None,
    owner_lock_identity: tuple[int, int, int, int] | None = None,
    directory_identities: dict[str, tuple[int, int, int, int]] | None = None,
    developer_binding_root_identity: tuple[int, int, int, int] | None = None,
) -> str:
    return product_runtime_resource_digest(
        runtime_id=arguments["runtime_id"] if runtime_id is None else runtime_id,
        project_ids=arguments["project_ids"] if project_ids is None else project_ids,
        root_identity=arguments["root_identity"] if root_identity is None else root_identity,
        manifest_identity=(
            arguments["manifest_identity"] if manifest_identity is None else manifest_identity
        ),
        database_identities=(
            arguments["database_identities"] if database_identities is None else database_identities
        ),
        owner_lock_identity=(
            arguments["owner_lock_identity"] if owner_lock_identity is None else owner_lock_identity
        ),
        directory_identities=(
            arguments["directory_identities"]
            if directory_identities is None
            else directory_identities
        ),
        developer_binding_root_identity=developer_binding_root_identity,
    )


def test_fixed_resource_digest_is_canonical_and_covers_each_identity() -> None:
    project_ids = ("project.alpha",)
    project_root = hashlib.sha256(project_ids[0].encode("ascii")).hexdigest()
    directory_names = (
        "runner-locks",
        "runner-quota-waits",
        "runner-quota-observation-retries",
        "projects",
        f"projects/{project_root}",
        f"projects/{project_root}/workspaces",
        f"projects/{project_root}/workspace-records",
        f"projects/{project_root}/git-home",
        "runner-locks/project.alpha",
    )
    directories = {name: (1, index + 10, 1000, 0o700) for index, name in enumerate(directory_names)}
    database_names = (
        "artifacts.sqlite",
        "configuration.sqlite",
        "execution.sqlite",
        "invocations.sqlite",
        "product-catalog.sqlite",
        "product-submissions.sqlite",
        "product-task-resumes.sqlite",
        "product-task-cancellations.sqlite",
        "runtime-control.sqlite",
        "tasks.sqlite",
    )
    databases = {name: (1, index + 20) for index, name in enumerate(database_names)}
    arguments: _ResourceDigestArguments = {
        "runtime_id": "runtime.local",
        "project_ids": project_ids,
        "root_identity": (1, 2),
        "manifest_identity": (1, 3, "a" * 64),
        "database_identities": databases,
        "owner_lock_identity": (1, 4, 1000, 0o600),
        "directory_identities": directories,
    }
    digest = _resource_digest(arguments)
    expected_payload = {
        "binding_format": 4,
        "directories": [
            {
                "device": identity[0],
                "inode": identity[1],
                "mode": identity[3],
                "name": name,
                "owner": identity[2],
            }
            for name, identity in sorted(directories.items())
        ],
        "format": "agent-harness-product-fixed-resource-v4",
        "manifest": {"device": 1, "inode": 3, "sha256": "a" * 64},
        "mode": "PRODUCT_DISPATCH",
        "owner_lock": {
            "device": 1,
            "inode": 4,
            "mode": 0o600,
            "name": "runtime-owner.lock",
            "owner": 1000,
        },
        "projects": ["project.alpha"],
        "root": {"device": 1, "inode": 2},
        "runtime_id": "runtime.local",
        "stores": [
            {"device": databases[name][0], "inode": databases[name][1], "name": name}
            for name in database_names
        ],
    }
    expected_digest = hashlib.sha256(
        json.dumps(
            expected_payload,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("ascii")
    ).hexdigest()
    assert digest == expected_digest
    assert digest == _resource_digest(arguments)
    assert digest == _resource_digest(
        arguments,
        database_identities=dict(reversed(tuple(databases.items()))),
        directory_identities=dict(reversed(tuple(directories.items()))),
    )

    changed = dict(databases)
    for name in database_names:
        changed[name] = (changed[name][0], changed[name][1] + 100)
        assert _resource_digest(arguments, database_identities=changed) != digest
        changed[name] = databases[name]
    changed_directories = dict(directories)
    for name in directory_names:
        original = changed_directories[name]
        changed_directories[name] = (original[0], original[1] + 100, original[2], original[3])
        assert _resource_digest(arguments, directory_identities=changed_directories) != digest
        changed_directories[name] = original
    assert _resource_digest(arguments, root_identity=(1, 22)) != digest
    assert _resource_digest(arguments, manifest_identity=(1, 3, "b" * 64)) != digest
    assert _resource_digest(arguments, owner_lock_identity=(1, 5, 1000, 0o600)) != digest
    pinned_digest = _resource_digest(arguments, developer_binding_root_identity=(1, 6, 1000, 0o700))
    assert pinned_digest != digest
    for changed_identity in (
        (1, 7, 1000, 0o700),
        (1, 6, 1001, 0o700),
        (1, 6, 1000, 0o750),
    ):
        assert (
            _resource_digest(arguments, developer_binding_root_identity=changed_identity)
            != pinned_digest
        )
    maximum_id = "p" * 64
    assert _resource_digest(arguments, runtime_id=maximum_id)
    maximum_project_root = hashlib.sha256(maximum_id.encode("ascii")).hexdigest()
    maximum_project_directory_names = (
        "runner-locks",
        "runner-quota-waits",
        "runner-quota-observation-retries",
        "projects",
        f"projects/{maximum_project_root}",
        f"projects/{maximum_project_root}/workspaces",
        f"projects/{maximum_project_root}/workspace-records",
        f"projects/{maximum_project_root}/git-home",
        f"runner-locks/{maximum_id}",
    )
    maximum_project_directories = {
        name: (1, index + 10, 1000, 0o700)
        for index, name in enumerate(maximum_project_directory_names)
    }
    assert _resource_digest(
        arguments,
        project_ids=(maximum_id,),
        directory_identities=maximum_project_directories,
    )
    for invalid_runtime_id in ("Runtime.Local", "runtime..local", "p" * 65):
        with pytest.raises(ValueError, match="Runtime ID is invalid"):
            _resource_digest(arguments, runtime_id=invalid_runtime_id)
    for invalid_project_id in ("Project.alpha", "project..alpha", "p" * 65):
        with pytest.raises(ValueError, match="Project ID is invalid"):
            _resource_digest(arguments, project_ids=(invalid_project_id,))
    with pytest.raises(ValueError, match="supported bound"):
        _resource_digest(arguments, root_identity=(1, 2**64))


def test_process_controller_starts_and_stops_isolated_child(tmp_path: Path) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    controller = ProductRuntimeProcessController(root, RUNTIME)

    started = controller.start(_runtime_command("command.controller.start", "START", 0))
    assert started.wait_status == "RESOLVED"
    assert started.command is not None and started.command.outcome == "SUCCEEDED"
    assert started.inspection.head is not None
    assert started.inspection.head.owner is not None
    assert started.inspection.head.owner.state == "RUNNING"
    assert started.inspection.lock_status == "CONTENDED"
    owner_key = (
        started.inspection.head.owner.identity.runtime_id,
        started.inspection.head.owner.identity.generation,
        started.inspection.head.owner.identity.owner_token,
    )
    assert owner_key in controller._owned_children
    assert controller._owned_children[owner_key].pid == started.inspection.head.owner.process.pid

    stopped = controller.stop(_runtime_command("command.controller.stop", "STOP", 1))
    assert stopped.wait_status == "RESOLVED"
    assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
    assert stopped.command.runtime_state == "STOPPED"
    assert stopped.inspection.head is not None
    assert stopped.inspection.head.owner is not None
    assert stopped.inspection.head.owner.state == "STOPPED"
    assert stopped.inspection.lock_status == "AVAILABLE"
    assert stopped.child_exit_code == 0


def test_process_controller_skips_spawn_when_binding_exceeds_start_deadline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    controller = ProductRuntimeProcessController(root, RUNTIME)
    original_pin = controller._service.pin_launch_binding

    def delayed_pin(*, start_command_id: str | None = None) -> ProductRuntimeLaunchBinding:
        binding = original_pin(start_command_id=start_command_id)
        time.sleep(1.1)
        return binding

    def unexpected_popen(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
        raise AssertionError("child process launched after START deadline")

    monkeypatch.setattr(controller._service, "pin_launch_binding", delayed_pin)
    monkeypatch.setattr(subprocess, "Popen", unexpected_popen)
    result = controller.start(
        _runtime_command("command.controller.deadline", "START", 0, seconds=1)
    )
    assert result.wait_status == "TIMED_OUT"
    assert not result.spawned_candidate
    assert controller._candidates == []
    assert result.command is not None and result.command.outcome == "PENDING"
    direct = SQLiteRuntimeControlStore(
        root / "runtime-control.sqlite", RUNTIME, mode="PRODUCT_DISPATCH", existing_only=True
    )
    head = direct.get_head()
    assert head.last_generation == 0
    assert head.owner is None


def test_process_controller_competing_candidates_bind_only_durable_owner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    command = _runtime_command("command.controller.shared", "START", 0)
    real_launch = ProductRuntimeProcessController._launch
    launch_barrier = threading.Barrier(2)

    def synchronized_launch(
        controller: ProductRuntimeProcessController,
        start_command: RuntimeCommand,
        binding: ProductRuntimeLaunchBinding,
        command_end: float,
    ) -> subprocess.Popen[bytes]:
        launch_barrier.wait(timeout=5)
        return real_launch(controller, start_command, binding, command_end)

    def start_from_thread() -> tuple[
        ProductRuntimeProcessController, ProductRuntimeProcessCommandResult
    ]:
        controller = ProductRuntimeProcessController(root, RUNTIME)
        return controller, controller.start(command)

    monkeypatch.setattr(ProductRuntimeProcessController, "_launch", synchronized_launch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = tuple(pool.submit(start_from_thread) for _ in range(2))
        outcomes = tuple(result.result(timeout=10) for result in results)
    controllers = tuple(outcome[0] for outcome in outcomes)
    started = tuple(outcome[1] for outcome in outcomes)

    assert all(
        result.command is not None and result.command.outcome == "SUCCEEDED" for result in started
    )
    head = ProductRuntimeCommandService(root, RUNTIME).get_head()
    assert head.owner is not None and head.owner.state == "RUNNING"
    owner_pid = head.owner.process.pid
    matching = [
        (controller, candidate.process)
        for controller in controllers
        for candidate in controller._candidates
        if candidate.process.pid == owner_pid
    ]
    assert len(matching) == 1
    owning_controller, winning_child = matching[0]
    owner_key = (RUNTIME, head.owner.identity.generation, head.owner.identity.owner_token)
    observation = owning_controller.inspect(command.command_id)
    assert owning_controller._owned_children.get(owner_key) is winning_child, (
        observation.command,
        observation.head,
        observation.process,
        winning_child.pid,
    )
    losing_controller = controllers[0] if controllers[1] is owning_controller else controllers[1]
    assert owner_key not in losing_controller._owned_children

    monkeypatch.setattr(ProductRuntimeProcessController, "_launch", real_launch)
    stop_command = _runtime_command("command.controller.shared.stop", "STOP", 1, seconds=60)
    first_stop_observation = losing_controller.stop(stop_command)
    assert first_stop_observation.wait_status == "TIMED_OUT"
    assert first_stop_observation.command is not None
    assert first_stop_observation.command.outcome == "SUCCEEDED"
    assert owning_controller.inspect(command.command_id).status == "KNOWN"
    assert winning_child.poll() == 0

    stopped = losing_controller.stop(stop_command)
    assert stopped.command is not None and stopped.command.outcome == "SUCCEEDED"
    assert stopped.wait_status == "RESOLVED"
    assert stopped.inspection.lock_status == "AVAILABLE"
    assert stopped.inspection.process is not None
    assert stopped.inspection.process.status in ("ABSENT", "DIFFERENT_IDENTITY")


_FIXED_DATABASE_NAMES = (
    "artifacts.sqlite",
    "configuration.sqlite",
    "execution.sqlite",
    "invocations.sqlite",
    "product-catalog.sqlite",
    "product-submissions.sqlite",
    "product-task-resumes.sqlite",
    "product-task-cancellations.sqlite",
    "runtime-control.sqlite",
    "tasks.sqlite",
)
_PROJECT_ROOT = hashlib.sha256(b"project.alpha").hexdigest()
_PROJECT_ROOT_BETA = hashlib.sha256(b"project.beta").hexdigest()
_FIXED_REPLACEMENT_TARGETS = (
    "root",
    "manifest",
    "control",
    "owner-lock",
    *(f"store:{name}" for name in _FIXED_DATABASE_NAMES),
    "directory:runner-locks",
    "directory:runner-quota-waits",
    "directory:runner-quota-observation-retries",
    "directory:projects",
    f"directory:projects/{_PROJECT_ROOT}",
    f"directory:projects/{_PROJECT_ROOT}/workspaces",
    f"directory:projects/{_PROJECT_ROOT}/workspace-records",
    f"directory:projects/{_PROJECT_ROOT}/git-home",
    f"directory:projects/{_PROJECT_ROOT_BETA}",
    f"directory:projects/{_PROJECT_ROOT_BETA}/workspaces",
    f"directory:projects/{_PROJECT_ROOT_BETA}/workspace-records",
    f"directory:projects/{_PROJECT_ROOT_BETA}/git-home",
    "directory:runner-locks/project.alpha",
    "directory:runner-locks/project.beta",
)


@pytest.mark.parametrize("replacement_target", _FIXED_REPLACEMENT_TARGETS)
def test_process_controller_child_rejects_pinned_file_replacement_before_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replacement_target: str,
) -> None:
    root = _valid_root(tmp_path)
    lease = LocalOwnerLock(root).acquire()
    lease.close()
    controller = ProductRuntimeProcessController(root, RUNTIME)
    original_control = root / "runtime-control.sqlite"
    preserved_root = tmp_path / "state.original"
    replacement_bytes: list[bytes] = []
    launched: list[subprocess.Popen[bytes]] = []
    real_launch = controller._launch

    def replace_then_launch(
        command: RuntimeCommand,
        binding: ProductRuntimeLaunchBinding,
        command_end: float,
    ) -> subprocess.Popen[bytes]:
        replacement_bytes.append(original_control.read_bytes())
        if replacement_target == "root":
            root.rename(preserved_root)
            shutil.copytree(preserved_root, root)
        elif replacement_target == "manifest":
            manifest = root / "product-runtime.json"
            replacement = root / "replacement.json"
            replacement.write_bytes(manifest.read_bytes())
            replacement.replace(manifest)
        elif replacement_target == "control":
            replacement = root / "replacement.sqlite"
            replacement.write_bytes(original_control.read_bytes())
            replacement.chmod(0o600)
            replacement.replace(original_control)
        elif replacement_target == "owner-lock":
            original = root / "runtime-owner.lock"
            replacement = root / "runtime-owner.replacement"
            replacement.write_bytes(original.read_bytes())
            replacement.chmod(0o600)
            replacement.replace(original)
        elif replacement_target.startswith("store:"):
            store = root / replacement_target.removeprefix("store:")
            replacement = store.with_suffix(".replacement")
            replacement.write_bytes(store.read_bytes())
            replacement.chmod(0o600)
            replacement.replace(store)
        else:
            relative = replacement_target.removeprefix("directory:")
            directory = root / relative
            backup = directory.with_name(directory.name + ".original")
            replacement = directory.with_name(directory.name + ".replacement")
            shutil.copytree(directory, replacement)
            directory.rename(backup)
            replacement.rename(directory)
        child = real_launch(command, binding, command_end)
        launched.append(child)
        return child

    monkeypatch.setattr(controller, "_launch", replace_then_launch)
    result = controller.start(_runtime_command("command.controller.race", "START", 0))
    assert result.wait_status == "TIMED_OUT"
    assert launched
    assert launched[0].wait(timeout=10) != 0
    direct = SQLiteRuntimeControlStore(
        (preserved_root if replacement_target == "root" else root) / "runtime-control.sqlite",
        RUNTIME,
        mode="PRODUCT_DISPATCH",
        existing_only=True,
    )
    head = direct.get_head()
    record = direct.get_command("command.controller.race")
    assert head.last_generation == 0
    assert head.owner is None
    assert record is not None and record.outcome == "PENDING"
    control_path = (
        preserved_root if replacement_target == "root" else root
    ) / "runtime-control.sqlite"
    assert replacement_bytes and control_path.read_bytes() == replacement_bytes[0]


@pytest.mark.parametrize(
    "directory_name",
    (
        "runner-locks",
        "runner-quota-waits",
        "runner-quota-observation-retries",
        "projects",
        f"projects/{_PROJECT_ROOT}",
        f"projects/{_PROJECT_ROOT}/workspaces",
        f"projects/{_PROJECT_ROOT}/workspace-records",
        f"projects/{_PROJECT_ROOT}/git-home",
        "runner-locks/project.alpha",
    ),
)
def test_product_factory_refuses_missing_fixed_directory_without_recreating_it(
    tmp_path: Path, directory_name: str
) -> None:
    root = _valid_root(tmp_path)
    missing = root / directory_name
    shutil.rmtree(missing)
    with pytest.raises(ProductResourcePathError):
        ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    assert not missing.exists()


def test_launch_binding_supports_unsigned_inode_identity_bounds() -> None:
    maximum = 2**64 - 1
    binding = ProductRuntimeLaunchBinding(
        root_device=maximum,
        root_inode=maximum,
        manifest_device=maximum,
        manifest_inode=maximum,
        manifest_sha256="a" * 64,
        control_device=maximum,
        control_inode=maximum,
        resource_digest="a" * 64,
    )
    assert binding.root_inode == maximum
    with pytest.raises(ValueError, match="supported bound"):
        ProductRuntimeLaunchBinding(
            root_device=0,
            root_inode=maximum + 1,
            manifest_device=0,
            manifest_inode=0,
            manifest_sha256="a" * 64,
            control_device=0,
            control_inode=0,
            resource_digest="a" * 64,
        )
