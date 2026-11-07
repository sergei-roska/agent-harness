"""Recovery-only reconciliation before a new Product Runtime generation."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    BoundaryProof,
    ProcessBoundary,
    RecoveryOutcome,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.runtime.local import (
    LocalOwnerLock,
    observe_process,
    read_current_process_identity,
)
from agent_harness.runtime.product_resources import ProductRuntimeResources, _fake_quota_observer
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.runtime_control import RecoverAbandoned, RuntimeControlWriteRequest
from agent_harness.state.tasks import TaskKey, TaskPage, TaskPageCursor

_PAGE_SIZE = 128
_TERMINAL_TASK_STATES = frozenset(("COMPLETED", "FAILED", "CANCELLED"))


@dataclass(frozen=True)
class ProductRecoveryAssessment:
    status: Literal["READY", "SAFELY_PARKED", "GLOBAL_UNSAFE"]
    task_count: int = 0
    parked_count: int = 0
    detail: str = ""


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
    if owner.execution_basis != "FIXED_FAKE_V1":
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
