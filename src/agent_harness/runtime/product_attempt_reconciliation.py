"""Explicit stopped-owner Product Attempt reconciliation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_harness.contracts.runtime import RuntimeOwnerRecord
from agent_harness.core.product_projection import ProductProjection
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    BoundaryProof,
    ProcessBoundaryContext,
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
)
from agent_harness.providers import FakeProviderAdapter
from agent_harness.providers.codex.process_use import (
    TaskAttemptProcessUseIntentV2,
    decode_process_use_intent_v2,
)
from agent_harness.providers.codex.process_use_recovery import (
    ProcessUseRecoverySession,
    recover_profile_process_use_session,
    validate_process_use_record,
)
from agent_harness.providers.codex.recovery_capsule import (
    RecoveryCapsuleV2,
    capsule_sha256,
    load_recovery_capsule,
)
from agent_harness.runtime.local import (
    LocalOwnerLock,
    LocalProcessObservationError,
    observe_process,
    read_current_boot_id,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_resources import (
    ProductProviderRuntimeConfigurationLoader,
    ProductRuntimeResourceFactory,
    ProductRuntimeResources,
    _fake_quota_observer,
)
from agent_harness.state.tasks import TaskKey


class ProductAttemptReconciliationError(Exception):
    """The explicit stopped-owner Attempt reconciliation cannot safely proceed."""


@dataclass
class _BoundaryCandidate:
    request: ProcessBoundaryRequest
    proof: ProcessBoundaryProofV2
    # None for a proof that rests on a host boot change: no process scope was re-observed.
    context: Any
    session: ProcessUseRecoverySession | None
    record: Any


@dataclass(frozen=True)
class _LocatedProcessUse:
    generation: int
    capsule: RecoveryCapsuleV2
    record: Any
    intent: TaskAttemptProcessUseIntentV2


class _NoStopGuard:
    def hold_stop(self, **_identity: Any) -> Any:
        raise ProductAttemptReconciliationError(
            "the exact Codex process scope is active; reconciliation did not stop it"
        )


class _ProcessBoundProof:
    def __init__(
        self,
        resources: ProductRuntimeResources,
        owner_lock: LocalOwnerLock,
        owner: RuntimeOwnerRecord,
        capsule: RecoveryCapsuleV2,
        project_id: str,
    ) -> None:
        if owner.provider_recovery_capsule_digest is None:
            raise ProductAttemptReconciliationError("the owner has no retained Codex capsule")
        self._resources = resources
        self._owner_lock = owner_lock
        self._owner = owner
        self._capsule = capsule
        self._project_id = project_id
        self._context = ProcessBoundaryContext(
            runtime_id=owner.identity.runtime_id,
            owner_generation=owner.identity.generation,
            capsule_digest=owner.provider_recovery_capsule_digest,
        )
        self._candidates: dict[int, _BoundaryCandidate] = {}

    @property
    def context(self) -> ProcessBoundaryContext:
        return self._context

    def _validate_authority(self) -> None:
        resources = self._resources
        self._owner_lock.validate_for_root(
            resources.paths.state_root, (resources.root_device, resources.root_inode)
        )
        resources.validate()
        head = resources.control.get_head()
        if (
            head.owner != self._owner
            or head.recovery_only
            or head.runtime_id != self._context.runtime_id
            or self._owner.state != "STOPPED"
            or self._owner.execution_basis != "CODEX_PROCESS_BOUND_V1"
        ):
            raise ProductAttemptReconciliationError("the stopped Product owner identity changed")
        if observe_process(self._owner.process).status not in (
            "ABSENT",
            "DIFFERENT_IDENTITY",
        ):
            raise ProductAttemptReconciliationError(
                "the Product owner process is present or unknown"
            )

    @asynccontextmanager
    async def _recovery_fence(self) -> AsyncIterator[None]:
        self._validate_authority()
        yield None
        self._validate_authority()

    def _generation_capsule(self, generation: int) -> RecoveryCapsuleV2 | None:
        if generation == self._context.owner_generation:
            return self._capsule
        capsule = load_recovery_capsule(
            self._resources.invocations, self._context.runtime_id, generation
        )
        return capsule if type(capsule) is RecoveryCapsuleV2 else None

    def _locate_process_use(self, request: ProcessBoundaryRequest) -> _LocatedProcessUse:
        """Find the one generation whose journal holds this Attempt's process use."""
        journal = self._resources.invocations
        runtime_id = self._context.runtime_id
        found: list[_LocatedProcessUse] = []
        for generation in range(self._context.owner_generation, 0, -1):
            capsule = self._generation_capsule(generation)
            if capsule is None:
                continue
            capsule_digest = capsule_sha256(capsule)
            cursor = None
            while True:
                page = journal.list_process_uses(runtime_id, generation, limit=64, cursor=cursor)
                for record in page.records:
                    parent = record.intent
                    if (
                        parent.runtime_id != runtime_id
                        or parent.owner_generation != generation
                        or parent.capsule_digest != capsule_digest
                    ):
                        raise ProductAttemptReconciliationError(
                            "a retained process-use record is inconsistent with its generation"
                        )
                    intent = decode_process_use_intent_v2(parent.intent_payload, parent, capsule)
                    if (
                        type(intent) is TaskAttemptProcessUseIntentV2
                        and intent.invocation_key == request.invocation_key
                    ):
                        found.append(_LocatedProcessUse(generation, capsule, record, intent))
                next_cursor = page.next_cursor
                if next_cursor is None:
                    break
                if (
                    cursor is not None
                    and next_cursor.after_process_use_id <= cursor.after_process_use_id
                ):
                    raise ProductAttemptReconciliationError(
                        "the process-use pagination cursor is inconsistent"
                    )
                cursor = next_cursor
        if len(found) != 1:
            raise ProductAttemptReconciliationError(
                "the Attempt does not select one exact process-use record"
            )
        located = found[0]
        if located.intent.profile_id != request.profile_id or request.profile_id not in {
            item.profile_id for item in located.capsule.profiles
        }:
            raise ProductAttemptReconciliationError("the Attempt boundary request is mismatched")
        return located

    def _boot_changed_since(self, generation: int) -> tuple[str, str] | None:
        """Return (recorded, current) boot IDs when the generation ran in an earlier boot."""
        try:
            current = read_current_boot_id()
        except LocalProcessObservationError:
            return None
        if generation == self._context.owner_generation:
            recorded = self._owner.process.boot_id
        else:
            owner = self._resources.control.get_owner_revision(generation, 1)
            if (
                owner is None
                or owner.identity.runtime_id != self._context.runtime_id
                or owner.identity.generation != generation
            ):
                return None
            recorded = owner.process.boot_id
        return (recorded, current) if recorded != current else None

    async def resolve(self, request: ProcessBoundaryRequest) -> ProcessBoundaryProofV2:
        if (
            type(request) is not ProcessBoundaryRequest
            or request.context != self._context
            or request.provider_id != "provider.codex"
            or request.invocation_key.scope.project_id != self._project_id
        ):
            raise ProductAttemptReconciliationError("the Attempt boundary request is mismatched")
        self._validate_authority()
        located = self._locate_process_use(request)
        self._validate_authority()
        boot = self._boot_changed_since(located.generation)
        if boot is not None:
            return self._resolve_boot_changed(request, located, boot)
        return await self._resolve_observed(request, located)

    def _resolve_boot_changed(
        self,
        request: ProcessBoundaryRequest,
        located: _LocatedProcessUse,
        boot: tuple[str, str],
    ) -> ProcessBoundaryProofV2:
        """A generation from an earlier host boot cannot have a live process scope."""
        validate_process_use_record(
            located.record,
            located.capsule,
            self._context.runtime_id,
            located.generation,
            request.profile_id,
        )
        proof = ProcessBoundaryProofV2(
            request=request,
            process_use_id=located.intent.process_use_id,
            unit_name=located.intent.unit_name,
            empty=True,
            detail=f"BOOT_CHANGED:{boot[0]}:{boot[1]}",
        )
        self._candidates[id(proof)] = _BoundaryCandidate(request, proof, None, None, located.record)
        return proof

    async def _resolve_observed(
        self, request: ProcessBoundaryRequest, located: _LocatedProcessUse
    ) -> ProcessBoundaryProofV2:
        capsule = located.capsule
        retained: list[bool] = []

        async def retain_proof(result: Any, profile_lock: Any) -> bool:
            self._validate_authority()
            profile_lock.revalidate()
            proof_ids = (
                *result.recovered_process_use_ids,
                *result.already_proven_empty_ids,
            )
            retained.append(len(proof_ids) == 1)
            return retained[-1]

        context = recover_profile_process_use_session(
            self._context.runtime_id,
            located.generation,
            request.profile_id,
            capsule,
            self._resources.invocations,
            recovery_fence=self._recovery_fence(),
            stop_guard=_NoStopGuard(),
            target_invocation_key=request.invocation_key,
            _locked_result_consumer=retain_proof,
            _authority_check=self._validate_authority,
        )
        session: ProcessUseRecoverySession | None = None
        try:
            session = await context.__aenter__()
            if not retained or not retained[-1]:
                raise ProductAttemptReconciliationError("the process-use proof was not retained")
            matches = []
            for record in session.journal_records:
                intent = decode_process_use_intent_v2(
                    record.intent.intent_payload, record.intent, capsule
                )
                if (
                    type(intent) is TaskAttemptProcessUseIntentV2
                    and intent.invocation_key == request.invocation_key
                ):
                    matches.append((record, intent))
            if len(matches) != 1:
                raise ProductAttemptReconciliationError(
                    "the Attempt does not select one exact process-use record"
                )
            record, intent = matches[0]
            if not record.events or record.events[-1].event_kind != "PROVEN_EMPTY":
                raise ProductAttemptReconciliationError(
                    "the exact Codex process-use record is not proven empty"
                )
            self._validate_authority()
            proof = ProcessBoundaryProofV2(
                request=request,
                process_use_id=intent.process_use_id,
                unit_name=intent.unit_name,
                empty=True,
                detail=(
                    f"PROVEN_EMPTY:{record.events[-1].sequence}:{record.events[-1].event_digest}"
                ),
            )
            self._candidates[id(proof)] = _BoundaryCandidate(
                request, proof, context, session, record
            )
            return proof
        except BaseException:
            if session is not None:
                await context.__aexit__(None, None, None)
            raise

    async def consume(self, request: ProcessBoundaryRequest, proof: ProcessBoundaryProofV2) -> bool:
        candidate = self._candidates.pop(id(proof), None)
        if (
            candidate is None
            or candidate.request != request
            or candidate.proof != proof
            or proof.empty is not True
        ):
            return False
        try:
            self._validate_authority()
            if candidate.session is not None:
                candidate.session.profile_lock.revalidate()
            current = self._resources.invocations.get_process_use(proof.process_use_id)
            if current is None or current != candidate.record:
                return False
            if candidate.session is not None and (
                not current.events or current.events[-1].event_kind != "PROVEN_EMPTY"
            ):
                return False
            self._validate_authority()
            return True
        except Exception:
            return False
        finally:
            if candidate.context is not None:
                await candidate.context.__aexit__(None, None, None)

    async def close_candidates(self) -> None:
        candidates = tuple(self._candidates.values())
        self._candidates.clear()
        for candidate in candidates:
            if candidate.context is not None:
                await candidate.context.__aexit__(None, None, None)


async def _fixed_fake_boundary(_profile_id: str) -> BoundaryProof:
    return BoundaryProof(empty=True, detail="FIXED_FAKE_V1 launches no provider process")


def reconcile_product_attempt(
    state_root: Path,
    runtime_id: str,
    project_id: str,
    task_id: str,
    attempt_id: str,
    reason: str,
) -> ProductProjection:
    """Reconcile one UNKNOWN Attempt under the stopped owner lock, without calling run()."""
    if not isinstance(state_root, Path) or not state_root.is_absolute():
        raise ProductAttemptReconciliationError("the Product state root is invalid")
    owner_lock = LocalOwnerLock(state_root, existing_only=True)
    try:
        with owner_lock:
            provider_observation = ProductProviderRuntimeConfigurationLoader(state_root).load()
            resources = ProductRuntimeResourceFactory(
                state_root,
                runtime_id,
                expected_provider_runtime_digest=provider_observation.launch_digest,
                allow_invocation_migrations=False,
            ).open_existing()
            resources.validate()
            owner = resources.control.get_head().owner
            if (
                owner is None
                or owner.state != "STOPPED"
                or resources.control.get_head().recovery_only
            ):
                raise ProductAttemptReconciliationError(
                    "Product Runtime must be cleanly STOPPED before reconciliation"
                )
            if observe_process(owner.process).status not in ("ABSENT", "DIFFERENT_IDENTITY"):
                raise ProductAttemptReconciliationError(
                    "the Product owner process is present or unknown"
                )
            if owner.execution_basis not in ("FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"):
                raise ProductAttemptReconciliationError(
                    "the Product owner execution basis is unsupported"
                )
            binding_index = next(
                (
                    index
                    for index, item in enumerate(resources.bindings)
                    if item.project_id == project_id
                ),
                None,
            )
            if binding_index is None:
                raise ProductAttemptReconciliationError(
                    "the Project is not bound to this Product Runtime"
                )
            key = TaskKey(project_id=project_id, task_id=task_id)
            task = resources.tasks.get_task(key)
            if (
                task is None
                or task.task.runner_kind != "PRODUCT"
                or task.task.state != "RECOVERING"
                or task.current_run is None
            ):
                raise ProductAttemptReconciliationError(
                    "the selected Product Task is not awaiting reconciliation"
                )

            boundary: _ProcessBoundProof | None = None
            runner_options: dict[str, Any]
            if owner.execution_basis == "FIXED_FAKE_V1":
                runner_options = {"process_boundary": _fixed_fake_boundary}
            else:
                capsule_digest = owner.provider_recovery_capsule_digest
                if capsule_digest is None:
                    raise ProductAttemptReconciliationError(
                        "the process-bound owner has no retained recovery capsule"
                    )
                resources.validate_retained_provider_recovery_capsule(
                    owner.identity.generation, capsule_digest
                )
                capsule = load_recovery_capsule(
                    resources.invocations,
                    runtime_id,
                    owner.identity.generation,
                    expected_sha256=capsule_digest,
                )
                if (
                    type(capsule) is not RecoveryCapsuleV2
                    or capsule_sha256(capsule) != capsule_digest
                    or not capsule.profiles
                ):
                    raise ProductAttemptReconciliationError(
                        "the retained process-bound capsule is invalid"
                    )
                boundary = _ProcessBoundProof(resources, owner_lock, owner, capsule, project_id)
                runner_options = {
                    "process_boundary_v2": boundary.resolve,
                    "process_boundary_context": boundary.context,
                    "process_boundary_proof_consumer_v2": boundary.consume,
                    # A stopped owner has no generation object to reuse. This local gate gives
                    # this one explicit reconciliation the same generation-scoped lease contract.
                    "process_use_gate": ProductProcessUseGate(str(owner.identity.generation)),
                    "process_use_generation": str(owner.identity.generation),
                }

            binding = resources.bindings[binding_index]
            runner = ProductRunner(
                state_root=state_root,
                project_id=project_id,
                role_id=binding.role_id,
                configuration_store=resources.configuration,
                execution_store=resources.execution,
                invocation_store=resources.invocations,
                content_store=resources.artifacts,
                task_store=resources.tasks,
                catalog=resources.catalog,
                workspaces=resources.workspace_managers[binding_index],
                adapter_factory=lambda _context: FakeProviderAdapter(fixture_test_only=True),
                quota_observer=_fake_quota_observer,
                existing_only_directories=True,
                **runner_options,
            )

            async def reconcile() -> ProductProjection:
                try:
                    return await runner.reconcile_attempt(
                        key,
                        attempt_id,
                        actor_kind="USER",
                        actor_id="operator.local",
                        reason=reason,
                    )
                finally:
                    if boundary is not None:
                        await boundary.close_candidates()

            projection = asyncio.run(reconcile())
            resources.validate()
            owner_lock.validate_for_root(
                resources.paths.state_root, (resources.root_device, resources.root_inode)
            )
            final_head = resources.control.get_head()
            if (
                final_head.owner != owner
                or final_head.recovery_only
                or observe_process(owner.process).status not in ("ABSENT", "DIFFERENT_IDENTITY")
            ):
                raise ProductAttemptReconciliationError(
                    "the Product owner changed during reconciliation"
                )
            final_task = resources.tasks.get_task(key)
            if (
                final_task is None
                or final_task.task.runner_kind != "PRODUCT"
                or final_task.task.state != "RECOVERING"
                or final_task.current_run != task.current_run
            ):
                raise ProductAttemptReconciliationError(
                    "reconciliation did not preserve the Task recovery boundary"
                )
            return projection
    except ProductAttemptReconciliationError:
        raise
    except Exception as error:
        raise ProductAttemptReconciliationError(
            "the explicit Product Attempt reconciliation was refused"
        ) from error


__all__ = ["ProductAttemptReconciliationError", "reconcile_product_attempt"]
