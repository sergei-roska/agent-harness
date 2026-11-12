from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, cast

import pytest
from test_codex_process_use import _manager_root_identity, _observation_v2
from test_product_owner_operation import _joined, _streams
from test_product_runtime_resource_factory import (
    _process_bound_generation_inputs,
    _valid_root,
)

from agent_harness.contracts import RunScope
from agent_harness.core.product_runner_types import (
    ProcessBoundaryProofV2,
    ProcessBoundaryRequest,
)
from agent_harness.providers.codex.process_supervisor import ProcessScopeSupervisor
from agent_harness.providers.codex.process_use import (
    TaskAttemptProcessUseIntentV2,
    build_process_use_intent_v2,
    encode_observed_process_use_v2,
)
from agent_harness.providers.codex.process_use_recovery import ProcessUseRecoverySession
from agent_harness.runtime.product_generation import (
    ProductRuntimeGeneration,
    ProductRuntimeGenerationError,
    _ProductGenerationOperationSource,
    _ProductRuntimeOwnerComposition,
)
from agent_harness.runtime.product_offline_composition import ProductOfflineComposition
from agent_harness.runtime.product_owner_operation import (
    ProductOwnerOperationCoordinator,
    ProductOwnerOperationError,
    TaskOwnerOperation,
    _OwnerOperationBinding,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.runtime.product_process_use_requests import (
    ProcessUseResolutionRequest,
    ProcessUseTerminalReply,
)
from agent_harness.state.invocations import (
    ProviderInvocationKey,
    ProviderProcessUseEvent,
    ProviderProcessUseEventInput,
    ProviderProcessUseRecord,
)
from agent_harness.state.tasks import TaskKey


def _event(
    intent: Any, sequence: int, kind: Literal["OBSERVED", "PROVEN_EMPTY"]
) -> ProviderProcessUseEvent:
    payload = f"{kind}:{sequence}".encode("ascii")
    return ProviderProcessUseEvent(
        process_use_id=intent.process_use_id,
        sequence=sequence,
        event_kind=kind,
        event_payload=payload,
        event_digest=hashlib.sha256(payload).hexdigest(),
        recorded_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_active_task_recovery_issues_and_consumes_one_exact_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, context = _process_bound_generation_inputs(root)
    pin = pins.entries[0][2]
    invocation_key = ProviderInvocationKey(
        scope=RunScope(project_id=pins.entries[0][0], task_id="task.active", run_id="run.active"),
        attempt_id="attempt.active",
        request_id="request.active",
    )
    user_service_root = (
        f"/user.slice/user-{pin.capsule.runtime_uid}.slice/user@{pin.capsule.runtime_uid}.service"
    )
    typed_intent, parent = build_process_use_intent_v2(
        pin.capsule,
        pin.profile_id,
        user_service_root,
        _manager_root_identity(pin.capsule, user_service_root),
        invocation_key=invocation_key,
        intent_at=datetime.now(UTC),
    )
    record = ProviderProcessUseRecord(
        intent=parent,
        intent_digest=hashlib.sha256(parent.intent_payload).hexdigest(),
        events=(_event(typed_intent, 1, "OBSERVED"), _event(typed_intent, 2, "PROVEN_EMPTY")),
    )
    session_lock: Any = SimpleNamespace(held=True, revalidate=lambda: None)
    session = ProcessUseRecoverySession(
        result=cast(Any, SimpleNamespace()),
        profile_lock=session_lock,
        journal_records=(record,),
    )
    lifecycle: list[str] = []
    block_session = False

    @asynccontextmanager
    async def fake_session(*_args: Any, **_kwargs: Any) -> Any:
        lifecycle.append("enter")
        try:
            if block_session:
                await asyncio.Event().wait()
            yield session
        finally:
            lifecycle.append("exit")
            session_lock.held = False

    monkeypatch.setattr(
        "agent_harness.runtime.product_generation.recover_profile_process_use_session",
        fake_session,
    )
    monkeypatch.setattr(
        "agent_harness.runtime.product_generation.decode_process_use_intent_v2",
        lambda *_args: typed_intent,
    )
    monkeypatch.setattr(
        "agent_harness.runtime.product_generation._read_generation_records",
        lambda *_args: (SimpleNamespace(record=record, intent=typed_intent),),
    )

    gate = SimpleNamespace(
        _active_lease=None,
        _admission_lease=None,
        _admission_task=None,
        admission_closed=False,
    )
    lease = SimpleNamespace(_gate=gate)
    gate._active_lease = lease
    gate._admission_lease = lease
    gate._admission_task = asyncio.current_task()
    task_lock = object()
    binding = SimpleNamespace(
        task_key=TaskKey(project_id=invocation_key.scope.project_id, task_id="task.active"),
        task_lock=task_lock,
        lease=lease,
        pins=pin,
    )
    finalizers: list[Any] = []

    class Coordinator:
        def _claim_completed_task_cleanup(self, key: ProviderInvocationKey) -> Any:
            assert key == invocation_key
            return binding

        def _validate_claimed_task_cleanup(self, *_args: Any, **_kwargs: Any) -> None:
            if gate.admission_closed:
                raise ProductRuntimeGenerationError("owner admission closed")

        def _register_owner_visit_finalizer(self, *_args: Any) -> None:
            finalizers.append(_args[-1])

    runtime: Any = object.__new__(ProductRuntimeGeneration)
    runtime.resources = resources
    runtime.owner_lock = owner_lock
    runtime.owner_identity = identity
    runtime._owner_operation_coordinator = Coordinator()
    runtime._active_boundary_candidates = {}
    composition = _ProductRuntimeOwnerComposition(
        pins=pins,
        launch_handler=cast(Any, lambda *_args: None),
        resolution_handler=cast(Any, lambda *_args: None),
        process_boundary_context=context,
        runner_composition=cast(Any, SimpleNamespace()),
        supervisors={},
        offline_composition=ProductOfflineComposition(),
    )
    request = ProcessBoundaryRequest(
        context=context,
        provider_id="provider.codex",
        profile_id=pin.profile_id,
        invocation_key=invocation_key,
    )
    resolver = runtime._owner_boundary_for_project(invocation_key.scope.project_id, composition)
    consumer = runtime._owner_boundary_consumer_for_project(
        invocation_key.scope.project_id, composition
    )

    proof = await resolver(request)
    assert proof == ProcessBoundaryProofV2(
        request=request,
        process_use_id=typed_intent.process_use_id,
        unit_name=typed_intent.unit_name,
        empty=True,
        detail=f"PROVEN_EMPTY:2:{record.events[-1].event_digest}",
    )
    assert lifecycle == ["enter"]
    assert await consumer(request, proof) is True
    assert lifecycle == ["enter", "exit"]
    assert session_lock.held is False
    assert await consumer(request, proof) is False
    assert len(finalizers) == 1
    await finalizers[0]()
    assert lifecycle == ["enter", "exit"]

    gate.admission_closed = False
    stopped_proof = await resolver(request)
    gate.admission_closed = True
    assert await consumer(request, stopped_proof) is False
    assert lifecycle == ["enter", "exit", "enter", "exit"]
    assert len(finalizers) == 2

    gate.admission_closed = False
    block_session = True
    canceled = asyncio.create_task(resolver(request))
    await asyncio.sleep(0)
    canceled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await canceled
    assert lifecycle == ["enter", "exit", "enter", "exit", "enter", "exit"]
    assert session_lock.held is False
    assert runtime._active_boundary_candidates == {}
    owner_lock.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ("stop_during_recovery", "missing_witness"))
async def test_active_task_recovery_refuses_when_stop_closes_admission(
    tmp_path: Path, failure: str
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, context = _process_bound_generation_inputs(root)
    pin = pins.entries[0][2]
    invocation_key = ProviderInvocationKey(
        scope=RunScope(project_id=pins.entries[0][0], task_id="task.active", run_id="run.active"),
        attempt_id="attempt.active",
        request_id="request.active",
    )
    gate = SimpleNamespace(admission_closed=False)
    binding = SimpleNamespace(
        task_key=TaskKey(project_id=invocation_key.scope.project_id, task_id="task.active"),
        task_lock=object(),
        lease=SimpleNamespace(_gate=gate),
    )
    session_entered = False

    class Coordinator:
        def _claim_completed_task_cleanup(self, _key: ProviderInvocationKey) -> Any:
            if failure == "missing_witness":
                raise ProductOwnerOperationError("no completed Task cleanup witness")
            return binding

        def _validate_claimed_task_cleanup(self, *_args: Any, **_kwargs: Any) -> None:
            if gate.admission_closed:
                raise ProductRuntimeGenerationError("owner admission closed")

    runtime: Any = object.__new__(ProductRuntimeGeneration)
    runtime.resources = resources
    runtime.owner_lock = owner_lock
    runtime.owner_identity = identity
    runtime._owner_operation_coordinator = Coordinator()
    runtime._active_boundary_candidates = {}

    @asynccontextmanager
    async def unexpected_session(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal session_entered
        session_entered = True
        try:
            gate.admission_closed = True
            _kwargs["_authority_check"]()
            yield None
        finally:
            pass

    from agent_harness.runtime import product_generation

    original = product_generation.recover_profile_process_use_session  # type: ignore[attr-defined]
    product_generation.recover_profile_process_use_session = unexpected_session  # type: ignore[attr-defined]
    try:
        composition = _ProductRuntimeOwnerComposition(
            pins=pins,
            launch_handler=cast(Any, lambda *_args: None),
            resolution_handler=cast(Any, lambda *_args: None),
            process_boundary_context=context,
            runner_composition=cast(Any, SimpleNamespace()),
            supervisors={},
            offline_composition=ProductOfflineComposition(),
        )
        request = ProcessBoundaryRequest(
            context=context,
            provider_id="provider.codex",
            profile_id=pin.profile_id,
            invocation_key=invocation_key,
        )
        resolver = runtime._owner_boundary_for_project(invocation_key.scope.project_id, composition)
        expected = (
            "requires accepted recovery evidence"
            if failure == "missing_witness"
            else "admission closed"
        )
        with pytest.raises(ProductRuntimeGenerationError, match=expected):
            await resolver(request)
        assert session_entered is (failure == "stop_during_recovery")
        assert runtime._active_boundary_candidates == {}
    finally:
        product_generation.recover_profile_process_use_session = original  # type: ignore[attr-defined]
        owner_lock.close()


@pytest.mark.asyncio
async def test_generation_source_allows_only_exact_active_recovery_append(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, _context = _process_bound_generation_inputs(root)
    pin = pins.entries[0][2]
    task_key = TaskKey(project_id=pins.entries[0][0], task_id="task.source")
    invocation_key = ProviderInvocationKey(
        scope=RunScope(
            project_id=task_key.project_id,
            task_id=task_key.task_id,
            run_id="run.source",
        ),
        attempt_id="attempt.source",
        request_id="request.source",
    )
    manager_root = pin.manager_anchor_identity.manager_control_group
    typed, parent = build_process_use_intent_v2(
        pin.capsule,
        pin.profile_id,
        manager_root,
        pin.manager_anchor_identity.manager_control_group_root_identity,
        invocation_key=invocation_key,
        intent_at=datetime.now(UTC),
    )
    observed = _observation_v2(cast(TaskAttemptProcessUseIntentV2, typed), pin.capsule)
    observed_payload = encode_observed_process_use_v2(observed, parent, typed, pin.capsule)
    resources.invocations.create_process_use_intent(parent)
    observed_event = resources.invocations.append_process_use_event(
        ProviderProcessUseEventInput(
            process_use_id=parent.process_use_id,
            sequence=1,
            event_kind="OBSERVED",
            event_payload=observed_payload,
            recorded_at=datetime.now(UTC),
        )
    )
    original = resources.invocations.get_process_use(parent.process_use_id)
    assert original is not None and original.events == (observed_event,)

    owner_task = asyncio.current_task()
    assert owner_task is not None
    gate = ProductProcessUseGate(str(identity.generation))
    lease = await gate.acquire(str(identity.generation))
    operation = TaskOwnerOperation(
        task_key=task_key,
        invocation_key=invocation_key,
        attempt_id=invocation_key.attempt_id,
        plan_digest="plan.source",
        profile_id=pin.profile_id,
    )
    binding = _OwnerOperationBinding(
        owner_task=owner_task,
        task_key=task_key,
        task_lock=SimpleNamespace(revalidate=lambda *_args: None),
        lease=lease,
        generation=str(identity.generation),
        pins=pin,
        kind="TASK",
        operation=operation,
        launch_evidence=cast(
            Any,
            SimpleNamespace(
                process_use_record=original,
                validate_for=lambda *_args: None,
            ),
        ),
    )
    source = _ProductGenerationOperationSource(resources, owner_lock, identity, asyncio.Event())
    source.validate(binding, for_launch=False, active_task_recovery=True)

    payload = b"{}"
    resources.invocations.append_process_use_event(
        ProviderProcessUseEventInput(
            process_use_id=parent.process_use_id,
            sequence=2,
            event_kind="PROVEN_EMPTY",
            event_payload=payload,
            recorded_at=datetime.now(UTC),
        )
    )
    source.validate(binding, for_launch=False, active_task_recovery=True)

    source.cancellation.set()
    with pytest.raises(ProductRuntimeGenerationError, match="open RUNNING owner authority"):
        source.validate(binding, for_launch=False, active_task_recovery=True)
    gate.release(lease)
    owner_lock.close()


@pytest.mark.asyncio
async def test_owner_coordinator_issues_and_claims_cleanup_witness_once(
    tmp_path: Path,
) -> None:
    root = _valid_root(tmp_path)
    resources, owner_lock, identity, pins, _context = _process_bound_generation_inputs(root)
    pin = pins.entries[0][2]
    task_key = TaskKey(project_id=pins.entries[0][0], task_id="task.witness")
    invocation_key = ProviderInvocationKey(
        scope=RunScope(
            project_id=task_key.project_id,
            task_id=task_key.task_id,
            run_id="run.witness",
        ),
        attempt_id="attempt.witness",
        request_id="request.witness",
    )
    manager_root = pin.manager_anchor_identity.manager_control_group
    typed, parent = build_process_use_intent_v2(
        pin.capsule,
        pin.profile_id,
        manager_root,
        pin.manager_anchor_identity.manager_control_group_root_identity,
        invocation_key=invocation_key,
        intent_at=datetime.now(UTC),
    )
    observed = _observation_v2(cast(TaskAttemptProcessUseIntentV2, typed), pin.capsule)
    observed_payload = encode_observed_process_use_v2(observed, parent, typed, pin.capsule)
    resources.invocations.create_process_use_intent(parent)
    observed_event = resources.invocations.append_process_use_event(
        ProviderProcessUseEventInput(
            process_use_id=parent.process_use_id,
            sequence=1,
            event_kind="OBSERVED",
            event_payload=observed_payload,
            recorded_at=datetime.now(UTC),
        )
    )
    original = resources.invocations.get_process_use(parent.process_use_id)
    assert original is not None and original.events == (observed_event,)

    owner_task = asyncio.current_task()
    assert owner_task is not None
    gate = ProductProcessUseGate(str(identity.generation))
    lease = await gate.acquire(str(identity.generation))
    task_lock = SimpleNamespace(revalidate=lambda *_args: None)
    operation = TaskOwnerOperation(
        task_key=task_key,
        invocation_key=invocation_key,
        attempt_id=invocation_key.attempt_id,
        plan_digest="plan.witness",
        profile_id=pin.profile_id,
    )
    streams = _streams()
    receipt = await _joined(streams)
    supervisor = object.__new__(ProcessScopeSupervisor)
    supervisor._process_waited = True
    supervisor._output_endpoints_finalized = True
    supervisor._lock = None
    evidence: Any = SimpleNamespace(
        placement=SimpleNamespace(streams=streams),
        supervisor=supervisor,
        process_use_record=original,
        validate_for=lambda *_args: None,
    )
    binding = _OwnerOperationBinding(
        owner_task=owner_task,
        task_key=task_key,
        task_lock=task_lock,
        lease=lease,
        generation=str(identity.generation),
        pins=pin,
        kind="TASK",
        operation=operation,
        profile_lock=cast(Any, SimpleNamespace(held=False)),
        launch_evidence=evidence,
        session_join=cast(Any, receipt),
        resolution_request=ProcessUseResolutionRequest(
            request_id="owner.request.witness",
            result_id="owner.result.witness",
            resolution="FINISH",
        ),
        terminal_reply=ProcessUseTerminalReply(
            request_id="owner.request.witness",
            result_id="owner.result.witness",
            resolution="RESOLVED",
        ),
        cleanup_attempted=True,
        scope_empty_proven=True,
        cleanup_guard=SimpleNamespace(),
    )
    cleanup_guard: Any = binding.cleanup_guard
    cleanup_guard._binding = binding
    source = _ProductGenerationOperationSource(resources, owner_lock, identity, asyncio.Event())
    coordinator = ProductOwnerOperationCoordinator(
        str(identity.generation),
        pin,
        cast(Any, lambda *_args: None),
        cast(Any, lambda *_args: None),
        generation_source=source,
    )
    coordinator._remember_completed_task_cleanup(binding)
    assert coordinator._completed_task_cleanup is binding

    async def foreign_claim() -> None:
        with pytest.raises(ProductOwnerOperationError, match="stale"):
            coordinator._claim_completed_task_cleanup(invocation_key)

    foreign_task = asyncio.create_task(foreign_claim())
    await foreign_task
    assert coordinator._completed_task_cleanup is binding
    assert coordinator._claim_completed_task_cleanup(invocation_key) is binding
    assert coordinator._completed_task_cleanup is None
    with pytest.raises(ProductOwnerOperationError, match="no completed Task cleanup witness"):
        coordinator._claim_completed_task_cleanup(invocation_key)
    gate.release(lease)
    owner_lock.close()
