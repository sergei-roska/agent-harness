"""Recovery-only reconciliation before a new Product Runtime generation."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Literal

from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    BoundaryProof,
    ProcessBoundary,
    RecoveryOutcome,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.codex.process_use_recovery import recover_profile_process_uses
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    load_recovery_capsule,
)
from agent_harness.providers.codex.unit_stopper import RecoveryStopGuard
from agent_harness.runtime.local import (
    LocalOwnerLock,
    observe_process,
    read_current_process_identity,
)
from agent_harness.runtime.product_resources import ProductRuntimeResources, _fake_quota_observer
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.invocations import (
    ProcessUseJournalStore,
    ProviderProcessUseCursor,
    ProviderProcessUsePage,
)
from agent_harness.state.runtime_control import RecoverAbandoned, RuntimeControlWriteRequest
from agent_harness.state.tasks import TaskKey, TaskPage, TaskPageCursor

_PAGE_SIZE = 128
_TERMINAL_TASK_STATES = frozenset(("COMPLETED", "FAILED", "CANCELLED"))
_PROCESS_BOUND_EXECUTION_BASIS = "CODEX_PROCESS_BOUND_V1"


@dataclass(frozen=True)
class ProductRecoveryAssessment:
    status: Literal["READY", "SAFELY_PARKED", "GLOBAL_UNSAFE"]
    task_count: int = 0
    parked_count: int = 0
    detail: str = ""


class _ProductProcessRecoveryAuthority(RecoveryStopGuard):
    """Revalidate the already-held Product owner lock and recovery-only owner identity."""

    def __init__(
        self,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner_identity: RuntimeOwnerIdentity,
        resource_digest: str,
        capsule_digest: str,
    ) -> None:
        self._resources = resources
        self._owner_lock = owner_lock
        self._owner_identity = owner_identity
        self._resource_digest = resource_digest
        self._capsule_digest = capsule_digest

    def recovery_fence(self) -> AbstractAsyncContextManager[None]:
        return self._held()

    def hold_stop(
        self,
        *,
        runtime_id: str,
        owner_generation: int,
        capsule_digest: str,
        process_use_id: str,
    ) -> AbstractAsyncContextManager[None]:
        if (
            runtime_id != self._owner_identity.runtime_id
            or owner_generation != self._owner_identity.generation
            or capsule_digest != self._capsule_digest
            or not process_use_id
        ):
            raise ValueError("Codex stop request differs from the recovery-only owner")
        return self._held()

    @asynccontextmanager
    async def _held(self) -> AsyncIterator[None]:
        self._validate()
        yield None
        self._validate()

    def _validate(self) -> None:
        resources = self._resources
        resources.validate()
        self._owner_lock.validate_for_root(
            resources.paths.state_root, (resources.root_device, resources.root_inode)
        )
        head = resources.control.get_head()
        owner = head.owner
        if (
            head.runtime_id != self._owner_identity.runtime_id
            or not head.recovery_only
            or owner is None
            or owner.identity != self._owner_identity
            or owner.state not in ("RECOVERY_REQUIRED", "FAILED")
            or owner.execution_basis != _PROCESS_BOUND_EXECUTION_BASIS
            or owner.resource_digest != self._resource_digest
            or owner.provider_recovery_capsule_digest != self._capsule_digest
        ):
            raise ValueError("Product recovery owner identity or retained basis changed")


def _load_process_bound_capsule(
    resources: ProductRuntimeResources,
    runtime_id: str,
    generation: int,
    expected_digest: str | None,
) -> RecoveryCapsuleV2:
    if expected_digest is None:
        raise ValueError("process-bound owner has no retained capsule digest")
    capsule = load_recovery_capsule(
        resources.invocations,
        runtime_id,
        generation,
        expected_sha256=expected_digest,
    )
    if (
        type(capsule) is not RecoveryCapsuleV2
        or capsule.runtime_id != runtime_id
        or capsule.candidate_generation != generation
        or capsule_sha256(capsule) != expected_digest
        or not capsule.profiles
    ):
        raise ValueError("retained process-bound capsule is invalid or incomplete")
    if not callable(getattr(resources.invocations, "list_process_uses", None)):
        raise ValueError("Product invocation store has no process-use journal")
    return capsule


def _validate_process_bound_journal_scope(
    journal: ProcessUseJournalStore,
    runtime_id: str,
    generation: int,
    capsule_digest: str,
    profile_ids: frozenset[str],
) -> None:
    cursor: ProviderProcessUseCursor | None = None
    watermark: int | None = None
    seen_ids: set[str] = set()
    seen_profiles: set[str] = set()
    while True:
        page = journal.list_process_uses(runtime_id, generation, limit=64, cursor=cursor)
        if type(page) is not ProviderProcessUsePage or len(page.records) > 64:
            raise ValueError("process-use journal page is invalid or oversized")
        for record in page.records:
            parent = record.intent
            if (
                parent.runtime_id != runtime_id
                or parent.owner_generation != generation
                or parent.capsule_digest != capsule_digest
                or parent.provider_id != "provider.codex"
                or parent.profile_id not in profile_ids
                or record.intent_digest != hashlib.sha256(parent.intent_payload).hexdigest()
                or parent.process_use_id in seen_ids
                or (cursor is not None and parent.process_use_id <= cursor.after_process_use_id)
            ):
                raise ValueError("process-use journal identity is outside the retained capsule")
            seen_ids.add(parent.process_use_id)
            seen_profiles.add(parent.profile_id)
        next_cursor = page.next_cursor
        if next_cursor is None:
            break
        if (
            next_cursor.runtime_id != runtime_id
            or next_cursor.owner_generation != generation
            or (
                cursor is not None
                and next_cursor.after_process_use_id <= cursor.after_process_use_id
            )
            or (watermark is not None and next_cursor.snapshot_rowid != watermark)
        ):
            raise ValueError("process-use journal cursor is inconsistent")
        watermark = next_cursor.snapshot_rowid
        cursor = next_cursor
    if seen_profiles != profile_ids:
        raise ValueError("a retained capsule profile has no process-use history")


def recover_abandoned_product_generation(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    *,
    expected_resource_digest: str,
    process_boundary: ProcessBoundary | None = None,
) -> ProductRecoveryAssessment:
    """Fence an abandoned owner, scan all Projects, then seal recovery completion."""
    owner_lock.validate_for_root(
        resources.paths.state_root, (resources.root_device, resources.root_inode)
    )
    resources.validate()
    head = resources.control.get_head()
    owner = head.owner
    if owner is None:
        return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="fenced owner is missing")
    if owner.execution_basis not in ("FIXED_FAKE_V1", _PROCESS_BOUND_EXECUTION_BASIS):
        return ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="owner execution basis is missing or unsupported"
        )
    if owner.resource_digest != expected_resource_digest:
        return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="owner resource digest changed")
    try:
        resources.validate_retained_provider_recovery_capsule(
            owner.identity.generation, owner.provider_recovery_capsule_digest
        )
    except Exception:
        return ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="retained recovery capsule is missing or invalid"
        )
    process_bound_capsule: RecoveryCapsuleV2 | None = None
    if owner.execution_basis == _PROCESS_BOUND_EXECUTION_BASIS:
        try:
            process_bound_capsule = _load_process_bound_capsule(
                resources,
                head.runtime_id,
                owner.identity.generation,
                owner.provider_recovery_capsule_digest,
            )
        except Exception:
            return ProductRecoveryAssessment(
                "GLOBAL_UNSAFE", detail="process-bound capsule or journal is unavailable"
            )
    completed = head.recovery_only and owner.state == "FAILED"
    if head.recovery_only and not completed and owner.state != "RECOVERY_REQUIRED":
        return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="recovery fence is inconsistent")
    try:
        observation = observe_process(owner.process)
    except Exception:
        return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="owner process is unknown")
    if observation.status not in ("ABSENT", "DIFFERENT_IDENTITY"):
        return ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="owner process is present or unknown"
        )
    if not completed:
        if owner.state not in ("STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED"):
            return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="owner is not recoverable")
        observer = read_current_process_identity()
        if not head.recovery_only:
            try:
                resources.control.apply(
                    RuntimeControlWriteRequest(
                        write_id=_write_id("fence"),
                        runtime_id=head.runtime_id,
                        expected_revision=head.revision,
                        operation=RecoverAbandoned(
                            expected_owner_identity=owner.identity,
                            observer_process=observer,
                            state="RECOVERY_REQUIRED",
                            reason="Abandoned Product owner requires recovery-only reconciliation.",
                            resource_digest=expected_resource_digest,
                            provider_recovery_capsule_digest=owner.provider_recovery_capsule_digest,
                            execution_basis=owner.execution_basis,
                        ),
                    )
                )
            except Exception:
                return ProductRecoveryAssessment(
                    "GLOBAL_UNSAFE", detail="recovery fence write failed"
                )

    if process_bound_capsule is not None:
        assert owner.provider_recovery_capsule_digest is not None
        authority = _ProductProcessRecoveryAuthority(
            resources,
            owner_lock,
            owner.identity,
            expected_resource_digest,
            owner.provider_recovery_capsule_digest,
        )

        async def recover_process_profiles() -> None:
            for profile in process_bound_capsule.profiles:
                await recover_profile_process_uses(
                    head.runtime_id,
                    owner.identity.generation,
                    profile.profile_id,
                    process_bound_capsule,
                    resources.invocations,
                    recovery_fence=authority.recovery_fence(),
                    stop_guard=authority,
                )

        try:
            assert owner.provider_recovery_capsule_digest is not None
            _validate_process_bound_journal_scope(
                resources.invocations,
                head.runtime_id,
                owner.identity.generation,
                owner.provider_recovery_capsule_digest,
                frozenset(profile.profile_id for profile in process_bound_capsule.profiles),
            )

            asyncio.run(recover_process_profiles())
        except Exception:
            return ProductRecoveryAssessment(
                "GLOBAL_UNSAFE", detail="Codex process-use journal or recovery failed"
            )

    assessment = asyncio.run(_scan_projects(resources, process_boundary))
    if assessment.status == "GLOBAL_UNSAFE":
        return assessment

    owner_lock.validate_for_root(
        resources.paths.state_root, (resources.root_device, resources.root_inode)
    )
    resources.validate()
    head = resources.control.get_head()
    if (
        head.owner is None
        or head.owner.identity != owner.identity
        or not head.recovery_only
        or head.owner.resource_digest != expected_resource_digest
        or head.owner.execution_basis != owner.execution_basis
        or head.owner.provider_recovery_capsule_digest != owner.provider_recovery_capsule_digest
    ):
        return ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="owner changed after recovery scan"
        )
    if not completed:
        try:
            resources.control.apply(
                RuntimeControlWriteRequest(
                    write_id=_write_id("complete"),
                    runtime_id=head.runtime_id,
                    expected_revision=head.revision,
                    operation=RecoverAbandoned(
                        expected_owner_identity=owner.identity,
                        observer_process=read_current_process_identity(),
                        state="FAILED",
                        reason="Recovery-only scan completed with all process boundaries proven.",
                        resource_digest=expected_resource_digest,
                        provider_recovery_capsule_digest=owner.provider_recovery_capsule_digest,
                        execution_basis=owner.execution_basis,
                    ),
                )
            )
        except Exception:
            return ProductRecoveryAssessment(
                "GLOBAL_UNSAFE", detail="recovery completion write failed"
            )
    return assessment


async def _scan_projects(
    resources: ProductRuntimeResources,
    process_boundary: ProcessBoundary | None,
) -> ProductRecoveryAssessment:
    automatic_fixed_fake_boundary = process_boundary is None
    effective_boundary = (
        _fixed_fake_process_boundary if automatic_fixed_fake_boundary else process_boundary
    )
    bindings = tuple(
        ProductProjectBinding(
            project_id=base.project_id,
            role_id=base.role_id,
            task_store=resources.tasks,
            runner=ProductRunner(
                state_root=resources.paths.state_root,
                project_id=base.project_id,
                role_id=base.role_id,
                configuration_store=resources.configuration,
                execution_store=resources.execution,
                invocation_store=resources.invocations,
                content_store=resources.artifacts,
                task_store=resources.tasks,
                catalog=resources.catalog,
                workspaces=resources.workspace_managers[index],
                adapter_factory=lambda _context: FakeProviderAdapter(fixture_test_only=True),
                quota_observer=_fake_quota_observer,
                process_boundary=effective_boundary,
                automatic_fixed_fake_boundary=automatic_fixed_fake_boundary,
                existing_only_directories=True,
            ),
        )
        for index, base in enumerate(resources.bindings)
    )
    return await _scan_bindings(bindings)


async def _fixed_fake_process_boundary(_profile_id: str) -> BoundaryProof:
    return BoundaryProof(empty=True, detail="FIXED_FAKE_V1 launches no provider process")


async def _scan_bindings(
    bindings: Sequence[ProductProjectBinding],
) -> ProductRecoveryAssessment:
    task_count = parked_count = 0
    for binding in bindings:
        after: TaskPageCursor | None = None
        seen_cursors: set[TaskPageCursor] = set()
        seen_tasks: set[str] = set()
        while True:
            try:
                page = binding.task_store.list_project_tasks(
                    binding.project_id, after=after, page_size=_PAGE_SIZE
                )
                if not isinstance(page, TaskPage):
                    return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="Task page is invalid")
                if len(page.items) > _PAGE_SIZE:
                    return ProductRecoveryAssessment(
                        "GLOBAL_UNSAFE", detail="Task page is oversized"
                    )
                if page.items and any(
                    item.task.project_id != binding.project_id for item in page.items
                ):
                    return ProductRecoveryAssessment(
                        "GLOBAL_UNSAFE", detail="Task page Project changed"
                    )
                task_ids = tuple(item.task.task_id for item in page.items)
                if len(task_ids) != len(set(task_ids)):
                    return ProductRecoveryAssessment(
                        "GLOBAL_UNSAFE", detail="Task page has duplicates"
                    )
                if any(task_id in seen_tasks for task_id in task_ids):
                    return ProductRecoveryAssessment(
                        "GLOBAL_UNSAFE", detail="Task repeats across pages"
                    )
                seen_tasks.update(task_ids)
                cursor = page.next_cursor
                if cursor is not None:
                    if (
                        cursor.project_id != binding.project_id
                        or cursor == after
                        or cursor in seen_cursors
                        or not page.items
                        or (
                            after is not None
                            and (cursor.created_at_us, cursor.task_id)
                            <= (after.created_at_us, after.task_id)
                        )
                    ):
                        return ProductRecoveryAssessment(
                            "GLOBAL_UNSAFE", detail="Task page cursor is invalid"
                        )
                    seen_cursors.add(cursor)
            except Exception:
                return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="Task page read failed")
            for record in page.items:
                task = record.task
                if task.runner_kind != "PRODUCT" or task.state in _TERMINAL_TASK_STATES:
                    continue
                task_count += 1
                try:
                    outcome: RecoveryOutcome = await binding.runner.recover(
                        TaskKey(project_id=binding.project_id, task_id=task.task_id)
                    )
                except Exception:
                    return ProductRecoveryAssessment(
                        "GLOBAL_UNSAFE", task_count, parked_count, "Task recovery failed"
                    )
                if outcome.status == "READY":
                    continue
                # A parked Task is safe only when ProductRunner carries fresh empty-boundary proof.
                if outcome.process_boundary == "PROVEN_EMPTY":
                    parked_count += 1
                    continue
                return ProductRecoveryAssessment(
                    "GLOBAL_UNSAFE", task_count, parked_count, "Task process boundary is unproven"
                )
            if cursor is None:
                break
            after = cursor
    status: Literal["READY", "SAFELY_PARKED"] = "SAFELY_PARKED" if parked_count else "READY"
    return ProductRecoveryAssessment(status, task_count, parked_count)


def _write_id(prefix: str) -> str:
    return f"product-recovery.{prefix}.{uuid.uuid4().hex}"


__all__ = ["ProductRecoveryAssessment", "recover_abandoned_product_generation"]
