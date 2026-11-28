"""Recovery-only reconciliation before a new Product Runtime generation."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal, cast

from agent_harness.contracts import ConfigurationSnapshot
from agent_harness.contracts.evaluation import UserReviewPlan, product_task_input_sha256
from agent_harness.contracts.execution import ExecutionBundle, RunScope
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.contracts.runtime import RuntimeOwnerIdentity
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    BoundaryProof,
    ProcessBoundary,
    ProcessBoundaryContext,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
    ProcessBoundaryV2,
    RecoveryOutcome,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.codex.process_use import TaskAttemptProcessUseIntentV2
from agent_harness.providers.codex.process_use_recovery import (
    ProcessUseRecoveryResult,
    recover_profile_process_use_session,
    recover_profile_process_uses,
    validate_process_use_record,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    load_recovery_capsule,
)
from agent_harness.providers.codex.unit_stopper import RecoveryStopGuard
from agent_harness.runtime.local import (
    LocalOwnerLock,
    LocalProcessObservationError,
    observe_process,
    read_current_boot_id,
    read_current_process_identity,
)
from agent_harness.runtime.product_process_use_generations import (
    LocatedProcessUse,
    ProcessUseLookupError,
    boot_change_since,
    locate_task_process_use,
)
from agent_harness.runtime.product_resources import ProductRuntimeResources, _fake_quota_observer
from agent_harness.runtime.product_scheduler import ProductProjectBinding
from agent_harness.state.execution import ExecutionStore, StoredExecutionBundle
from agent_harness.state.interfaces import ConfigurationStore
from agent_harness.state.invocations import (
    ProcessUseJournalStore,
    ProviderProcessUseCursor,
    ProviderProcessUsePage,
)
from agent_harness.state.product_submissions import (
    ProductSubmissionReceipt,
    ProductSubmissionStore,
    StoredProductSubmission,
)
from agent_harness.state.runtime_control import RecoverAbandoned, RuntimeControlWriteRequest
from agent_harness.state.tasks import TaskKey, TaskPage, TaskPageCursor

_PAGE_SIZE = 128
_TERMINAL_TASK_STATES = frozenset(("COMPLETED", "FAILED", "CANCELLED"))
_PROCESS_BOUND_EXECUTION_BASES = frozenset(
    ("CODEX_PROCESS_BOUND_V1", "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1")
)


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
            or owner.execution_basis not in _PROCESS_BOUND_EXECUTION_BASES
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
    if not callable(getattr(resources.invocations, "list_process_uses", None)) or not callable(
        getattr(resources.invocations, "get_process_use", None)
    ):
        raise ValueError("Product invocation store has no process-use journal")
    return capsule


def _validate_process_bound_journal_scope(
    journal: ProcessUseJournalStore,
    runtime_id: str,
    generation: int,
    capsule_digest: str,
    profile_ids: frozenset[str],
) -> dict[str, str]:
    cursor: ProviderProcessUseCursor | None = None
    watermark: int | None = None
    seen_ids: set[str] = set()
    process_use_profiles: dict[str, str] = {}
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
            process_use_profiles[parent.process_use_id] = parent.profile_id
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
    # A profile without records never launched a provider process: the intent record is written
    # before any launch, so there is nothing to recover for it.
    return process_use_profiles


def recover_abandoned_product_generation(
    resources: ProductRuntimeResources,
    owner_lock: LocalOwnerLock,
    *,
    expected_resource_digest: str,
    process_boundary: ProcessBoundary | None = None,
    offline_composition: object | None = None,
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
    if owner.execution_basis not in ("FIXED_FAKE_V1", *_PROCESS_BOUND_EXECUTION_BASES):
        return ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="owner execution basis is missing or unsupported"
        )
    if owner.resource_digest != expected_resource_digest:
        return ProductRecoveryAssessment("GLOBAL_UNSAFE", detail="owner resource digest changed")
    current_boot_id: str | None = None
    stored_boot_id: str | None = None
    try:
        resources.validate_retained_provider_recovery_capsule(
            owner.identity.generation, owner.provider_recovery_capsule_digest
        )
    except Exception:
        return ProductRecoveryAssessment(
            "GLOBAL_UNSAFE", detail="retained recovery capsule is missing or invalid"
        )
    process_bound_capsule: RecoveryCapsuleV2 | None = None
    if owner.execution_basis in _PROCESS_BOUND_EXECUTION_BASES:
        try:
            current_boot_id = read_current_boot_id()
        except LocalProcessObservationError:
            current_boot_id = None
        stored_boot_id = owner.process.boot_id
        from agent_harness.runtime.product_live_composition import ProductLiveCodexComposition
        from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
        from agent_harness.runtime.product_systemd_fake_composition import (
            ProductSystemdFakeComposition,
        )

        expected_compositions = (
            (ProductSystemdFakeComposition,)
            if owner.execution_basis == "CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1"
            else (ProductOfflineComposition, ProductLiveCodexComposition)
        )
        if type(offline_composition) not in expected_compositions:
            return ProductRecoveryAssessment(
                "GLOBAL_UNSAFE", detail="owner execution basis and composition differ"
            )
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
        try:
            cast(Any, offline_composition).validate_capsule(
                process_bound_capsule,
                stored_boot_id=stored_boot_id,
                current_boot_id=current_boot_id,
            )
        except Exception:
            return ProductRecoveryAssessment(
                "GLOBAL_UNSAFE", detail="retained fake AppServer identity changed"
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

    typed_process_boundary: ProcessBoundaryV2 | None = None
    process_boundary_context: ProcessBoundaryContext | None = None
    if process_bound_capsule is not None:
        assert owner.provider_recovery_capsule_digest is not None
        authority = _ProductProcessRecoveryAuthority(
            resources,
            owner_lock,
            owner.identity,
            expected_resource_digest,
            owner.provider_recovery_capsule_digest,
        )

        recovery_composition = (
            offline_composition if type(offline_composition) is ProductOfflineComposition else None
        )

        async def recover_process_profiles() -> dict[str, frozenset[str]]:
            recovered_ids: dict[str, frozenset[str]] = {}
            for profile in process_bound_capsule.profiles:
                if profile.profile_id not in process_use_profiles.values():
                    recovered_ids[profile.profile_id] = frozenset()
                    continue
                result = await recover_profile_process_uses(
                    head.runtime_id,
                    owner.identity.generation,
                    profile.profile_id,
                    process_bound_capsule,
                    resources.invocations,
                    recovery_fence=authority.recovery_fence(),
                    stop_guard=authority,
                    _offline_composition=recovery_composition,
                    stored_boot_id=stored_boot_id,
                    current_boot_id=current_boot_id,
                )
                if type(result) is not ProcessUseRecoveryResult:
                    raise ValueError("profile recovery returned an invalid result")
                completed_ids = (
                    *result.recovered_process_use_ids,
                    *result.already_proven_empty_ids,
                )
                if (
                    not completed_ids
                    or any(type(item) is not str or not item for item in completed_ids)
                    or len(set(completed_ids)) != len(completed_ids)
                ):
                    raise ValueError("profile recovery returned invalid process-use identities")
                recovered_ids[profile.profile_id] = frozenset(completed_ids)
            return recovered_ids

        try:
            assert owner.provider_recovery_capsule_digest is not None
            process_use_profiles = _validate_process_bound_journal_scope(
                resources.invocations,
                head.runtime_id,
                owner.identity.generation,
                owner.provider_recovery_capsule_digest,
                frozenset(profile.profile_id for profile in process_bound_capsule.profiles),
            )

            completed_by_profile = asyncio.run(recover_process_profiles())
            expected_ids_by_profile = {
                profile.profile_id: frozenset(
                    process_use_id
                    for process_use_id, record_profile_id in process_use_profiles.items()
                    if record_profile_id == profile.profile_id
                )
                for profile in process_bound_capsule.profiles
            }
            if completed_by_profile != expected_ids_by_profile:
                raise ValueError("profile recovery did not account for every generation record")

            process_boundary_context = ProcessBoundaryContext(
                runtime_id=head.runtime_id,
                owner_generation=owner.identity.generation,
                capsule_digest=owner.provider_recovery_capsule_digest,
            )

            async def resolve_attempt_boundary(
                request: ProcessBoundaryRequest,
            ) -> ProcessBoundaryProofV2:
                authority._validate()
                context = process_boundary_context
                if (
                    type(request) is not ProcessBoundaryRequest
                    or request.context != context
                    or request.provider_id != "provider.codex"
                    or request.profile_id not in completed_by_profile
                ):
                    raise ValueError("typed Task boundary request differs from the owner")
                fresh_process_use_profiles = _validate_process_bound_journal_scope(
                    resources.invocations,
                    context.runtime_id,
                    context.owner_generation,
                    context.capsule_digest,
                    frozenset(profile.profile_id for profile in process_bound_capsule.profiles),
                )
                if fresh_process_use_profiles != process_use_profiles:
                    raise ValueError("process-use generation journal changed after coordination")
                matches: list[tuple[str, str, str]] = []
                validated_records = {}
                for process_use_id, profile_id in process_use_profiles.items():
                    record = resources.invocations.get_process_use(process_use_id)
                    if record is None or record.intent.process_use_id != process_use_id:
                        raise ValueError("process-use record is unavailable during resolution")
                    validated = validate_process_use_record(
                        record,
                        process_bound_capsule,
                        context.runtime_id,
                        context.owner_generation,
                        profile_id,
                        stored_boot_id=stored_boot_id,
                        current_boot_id=current_boot_id,
                    )
                    if not validated.terminal:
                        raise ValueError("profile process-use record is not terminal")
                    validated_records[process_use_id] = record
                    parent = record.intent
                    intent = validated.intent
                    current_pass = process_use_id in completed_by_profile[profile_id]
                    if (
                        type(intent) is TaskAttemptProcessUseIntentV2
                        and parent.provider_id == request.provider_id
                        and parent.runtime_id == context.runtime_id
                        and parent.owner_generation == context.owner_generation
                        and parent.capsule_digest == context.capsule_digest
                        and intent.invocation_key == request.invocation_key
                    ):
                        if not current_pass:
                            raise ValueError(
                                "matching historical process use was not recovered in this pass"
                            )
                        matches.append((profile_id, process_use_id, parent.unit_name))
                if not matches:
                    authority._validate()
                    return await _older_generation_boundary_proof(
                        resources, context, request, authority, recovery_composition
                    )
                if len(matches) != 1:
                    raise ValueError("exactly one current-pass Task process-use record is required")
                matched_profile_id, matched_process_use_id, matched_unit_name = matches[0]
                if matched_profile_id != request.profile_id:
                    raise ValueError("matching process use belongs to a different profile")
                final_process_use_profiles = _validate_process_bound_journal_scope(
                    resources.invocations,
                    context.runtime_id,
                    context.owner_generation,
                    context.capsule_digest,
                    frozenset(profile.profile_id for profile in process_bound_capsule.profiles),
                )
                if final_process_use_profiles != process_use_profiles or any(
                    resources.invocations.get_process_use(process_use_id) != record
                    for process_use_id, record in validated_records.items()
                ):
                    raise ValueError("process-use history changed during typed resolution")
                authority._validate()
                return ProcessBoundaryProofV2(
                    request=request,
                    process_use_id=matched_process_use_id,
                    unit_name=matched_unit_name,
                    empty=True,
                    detail="current-pass Codex process-use history proves the exact Attempt empty",
                )

            typed_process_boundary = resolve_attempt_boundary
        except Exception:
            return ProductRecoveryAssessment(
                "GLOBAL_UNSAFE", detail="Codex process-use journal or recovery failed"
            )

    assessment = asyncio.run(
        _scan_projects(
            resources,
            process_boundary,
            typed_process_boundary,
            process_boundary_context,
        )
    )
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


class _NoStopGuard:
    """Older-generation proofs never stop a unit; an active one stays unproven."""

    def hold_stop(self, **_identity: Any) -> Any:
        raise ValueError("an older-generation process scope is active; recovery did not stop it")


async def _older_generation_boundary_proof(
    resources: ProductRuntimeResources,
    context: ProcessBoundaryContext,
    request: ProcessBoundaryRequest,
    authority: _ProductProcessRecoveryAuthority,
    offline_composition: object | None,
) -> ProcessBoundaryProofV2:
    """Prove an Attempt from an earlier owner generation empty.

    A different recorded host boot proves it without observation. In the same boot the exact
    unit and cgroup are observed fresh under that generation's capsule, the same proof the
    reconcile command uses; an active, unknown or mismatched scope raises and stays unproven.
    """

    def capsule_for(generation: int) -> RecoveryCapsuleV2 | None:
        capsule = load_recovery_capsule(resources.invocations, context.runtime_id, generation)
        return capsule if type(capsule) is RecoveryCapsuleV2 else None

    try:
        located = locate_task_process_use(
            resources.invocations,
            context.runtime_id,
            context.owner_generation - 1,
            request.invocation_key,
            capsule_for,
        )
        try:
            current_boot: str | None = read_current_boot_id()
        except LocalProcessObservationError:
            current_boot = None
        boot = boot_change_since(
            resources.control, context.runtime_id, located.generation, current_boot
        )
    except ProcessUseLookupError as error:
        raise ValueError(str(error)) from error
    if located.intent.profile_id != request.profile_id or request.profile_id not in {
        item.profile_id for item in located.capsule.profiles
    }:
        raise ValueError("the older-generation process use belongs to a different profile")
    if boot is not None:
        validate_process_use_record(
            located.record,
            located.capsule,
            context.runtime_id,
            located.generation,
            request.profile_id,
            stored_boot_id=boot[0],
            current_boot_id=boot[1],
        )
        detail = f"BOOT_CHANGED:{boot[0]}:{boot[1]}"
    else:
        detail = await _observe_older_generation_empty(
            resources, context, request, located, authority, offline_composition
        )
    return ProcessBoundaryProofV2(
        request=request,
        process_use_id=located.intent.process_use_id,
        unit_name=located.intent.unit_name,
        empty=True,
        detail=detail,
    )


async def _observe_older_generation_empty(
    resources: ProductRuntimeResources,
    context: ProcessBoundaryContext,
    request: ProcessBoundaryRequest,
    located: LocatedProcessUse,
    authority: _ProductProcessRecoveryAuthority,
    offline_composition: object | None,
) -> str:
    """Fresh exact-unit proof for one Attempt, under the owning generation's capsule.

    No profile lock is held by the recovery scan at this point: the abandoned generation's own
    coordinator pass released its lock, so the session takes and releases it here.
    """
    retained: list[bool] = []

    async def retain_proof(result: ProcessUseRecoveryResult, profile_lock: Any) -> bool:
        authority._validate()
        profile_lock.revalidate()
        retained.append(
            len((*result.recovered_process_use_ids, *result.already_proven_empty_ids)) == 1
        )
        return retained[-1]

    session_context = recover_profile_process_use_session(
        context.runtime_id,
        located.generation,
        request.profile_id,
        located.capsule,
        resources.invocations,
        recovery_fence=authority.recovery_fence(),
        stop_guard=_NoStopGuard(),
        target_invocation_key=request.invocation_key,
        _locked_result_consumer=retain_proof,
        _authority_check=authority._validate,
        _offline_composition=offline_composition,
    )
    async with session_context as session:
        if not retained or not retained[-1]:
            raise ValueError("the older-generation process-use proof was not retained")
        matches = [
            record
            for record in session.journal_records
            if record.intent.process_use_id == located.intent.process_use_id
        ]
        if len(matches) != 1 or not matches[0].events:
            raise ValueError("the older-generation Attempt does not select one process-use record")
        last = matches[0].events[-1]
        if last.event_kind != "PROVEN_EMPTY":
            raise ValueError("the older-generation process-use record is not proven empty")
        authority._validate()
        return f"PROVEN_EMPTY:{last.sequence}:{last.event_digest}"


async def _scan_projects(
    resources: ProductRuntimeResources,
    process_boundary: ProcessBoundary | None,
    process_boundary_v2: ProcessBoundaryV2 | None = None,
    process_boundary_context: ProcessBoundaryContext | None = None,
) -> ProductRecoveryAssessment:
    automatic_fixed_fake_boundary = process_boundary is None and process_boundary_v2 is None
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
                process_boundary_v2=process_boundary_v2,
                process_boundary_context=process_boundary_context,
                automatic_fixed_fake_boundary=automatic_fixed_fake_boundary,
                existing_only_directories=True,
            ),
        )
        for index, base in enumerate(resources.bindings)
    )
    return await _scan_bindings(
        bindings, resources.submissions, resources.execution, resources.configuration
    )


async def _fixed_fake_process_boundary(_profile_id: str) -> BoundaryProof:
    return BoundaryProof(empty=True, detail="FIXED_FAKE_V1 launches no provider process")


async def _scan_bindings(
    bindings: Sequence[ProductProjectBinding],
    submissions: ProductSubmissionStore | None = None,
    execution: ExecutionStore | None = None,
    configuration: ConfigurationStore | None = None,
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
                is_recovery_task = (
                    task.runner_kind == "PRODUCT" and task.state not in _TERMINAL_TASK_STATES
                )
                if is_recovery_task:
                    task_count += 1
                if submissions is not None:
                    try:
                        queued = submissions.get_by_task(binding.project_id, task.task_id)
                    except Exception:
                        return ProductRecoveryAssessment(
                            "GLOBAL_UNSAFE",
                            task_count,
                            parked_count,
                            "submission queue read failed",
                        )
                    if queued is not None:
                        if type(queued) is not StoredProductSubmission:
                            return ProductRecoveryAssessment(
                                "GLOBAL_UNSAFE",
                                task_count,
                                parked_count,
                                "submission queue record is invalid",
                            )
                        if not _submission_matches_task(record, queued):
                            return ProductRecoveryAssessment(
                                "GLOBAL_UNSAFE",
                                task_count,
                                parked_count,
                                "submission queue scope or Task inputs differ",
                            )
                        if queued.receipt.delivery_state == "QUEUED":
                            if not _is_pristine_queued_submission(
                                record, queued, execution, configuration
                            ):
                                return ProductRecoveryAssessment(
                                    "GLOBAL_UNSAFE",
                                    task_count,
                                    parked_count,
                                    "queued submission lineage is not pristine",
                                )
                            continue
                        if queued.receipt.delivery_state != "RECONCILED":
                            return ProductRecoveryAssessment(
                                "GLOBAL_UNSAFE",
                                task_count,
                                parked_count,
                                "submission delivery state is invalid",
                            )
                if not is_recovery_task:
                    continue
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


def _is_pristine_queued_submission(
    head: object,
    queued: StoredProductSubmission,
    execution: ExecutionStore | None,
    configuration: ConfigurationStore | None,
) -> bool:
    """Recognize only exact ProductRunner.submit crash points before any Task visit."""
    from agent_harness.state.tasks import StoredTaskRecord

    if type(head) is not StoredTaskRecord or type(queued) is not StoredProductSubmission:
        return False
    task = head.task
    request = queued.request
    receipt = queued.receipt
    if (
        not _submission_matches_task(head, queued)
        or type(request) is not ProductTaskSubmissionRequest
        or type(receipt) is not ProductSubmissionReceipt
        or receipt.delivery_state != "QUEUED"
        or request.project_id != task.project_id
        or receipt.project_id != task.project_id
        or receipt.task_id != task.task_id
        or receipt.snapshot_id != task.snapshot_id
        or task.runner_kind != "PRODUCT"
        or task.state not in ("PENDING", "RUNNING")
        or (task.state == "PENDING" and head.storage_revision != 1)
        or (task.state == "RUNNING" and head.storage_revision != 2)
        or (task.state == "PENDING" and task.updated_at != task.created_at)
        or task.finished_at is not None
        or task.goal != request.goal
        or task.display_title != request.display_title
        or task.constraints != request.constraints
        or task.acceptance_criteria != request.acceptance_criteria
        or head.closure is not None
        or head.review is not None
        or task.result_artifact_refs
        or task.validation_artifact_refs
        or head.evaluation_plan_sha256
        != UserReviewPlan(task_input_sha256=product_task_input_sha256(task)).plan_sha256
    ):
        return False

    if configuration is None:
        return False
    try:
        snapshot = configuration.get_snapshot(task.project_id, receipt.snapshot_id)
    except Exception:
        return False
    if (
        type(snapshot) is not ConfigurationSnapshot
        or snapshot.snapshot_id != receipt.snapshot_id
        or snapshot.project.project_id != task.project_id
        or snapshot.project.config_revision != request.expected_project_revision
    ):
        return False

    current = head.current_run
    initial_scope = RunScope(project_id=task.project_id, task_id=task.task_id, run_id="run.1")
    if execution is None or not (
        (task.state == "RUNNING" and current == initial_scope)
        or (task.state == "PENDING" and current is None)
    ):
        return False
    try:
        stored_bundle = execution.get_run_bundle(initial_scope)
    except Exception:
        return False
    if stored_bundle is None:
        return task.state == "PENDING" and current is None
    if type(stored_bundle) is not StoredExecutionBundle:
        return False
    bundle = stored_bundle.bundle
    if type(bundle) is not ExecutionBundle:
        return False
    bundled_task = bundle.task
    run = bundle.run
    return not (
        bundle.snapshot != snapshot
        or bundled_task.project_id != task.project_id
        or bundled_task.task_id != task.task_id
        or bundled_task.snapshot_id != receipt.snapshot_id
        or bundled_task.runner_kind != "PRODUCT"
        or bundled_task.goal != request.goal
        or bundled_task.display_title != request.display_title
        or bundled_task.constraints != request.constraints
        or bundled_task.acceptance_criteria != request.acceptance_criteria
        or bundled_task.state != "PENDING"
        or bundled_task.finished_at is not None
        or bundled_task.result_artifact_refs
        or bundled_task.validation_artifact_refs
        or bundled_task.created_at != task.created_at
        or bundled_task.updated_at < task.created_at
        or run.scope != initial_scope
        or run.snapshot_id != receipt.snapshot_id
        or run.state != "RUNNING"
        or run.finished_at is not None
        or run.created_at < task.created_at
        or bundled_task.updated_at != run.created_at
        or run.updated_at != run.created_at
        or (task.state == "RUNNING" and run.updated_at > task.updated_at)
        or bundle.steps
        or bundle.attempts
        or bundle.actions
        or bundle.approvals
        or bundle.artifacts
    )


def _submission_matches_task(head: object, queued: StoredProductSubmission) -> bool:
    """Validate queue row scope and immutable Task inputs for every delivery state."""
    from agent_harness.state.tasks import StoredTaskRecord

    if type(head) is not StoredTaskRecord or type(queued) is not StoredProductSubmission:
        return False
    task = head.task
    request = queued.request
    receipt = queued.receipt
    return (
        type(request) is ProductTaskSubmissionRequest
        and type(receipt) is ProductSubmissionReceipt
        and head.key.project_id == task.project_id
        and head.key.task_id == task.task_id
        and request.project_id == task.project_id
        and receipt.project_id == task.project_id
        and receipt.task_id == task.task_id
        and receipt.snapshot_id == task.snapshot_id
        and task.runner_kind == "PRODUCT"
        and task.goal == request.goal
        and task.display_title == request.display_title
        and task.constraints == request.constraints
        and task.acceptance_criteria == request.acceptance_criteria
    )


def _write_id(prefix: str) -> str:
    return f"product-recovery.{prefix}.{uuid.uuid4().hex}"


__all__ = ["ProductRecoveryAssessment", "recover_abandoned_product_generation"]
