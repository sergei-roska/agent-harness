"""ProductRunner consumes typed Task-boundary candidates inside generation admission."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import ProcessBoundaryProofV2, RunnerRefused
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate


class _AfterConsumer(Exception):
    pass


def _recovery_runner(
    gate: ProductProcessUseGate,
    request: object,
    proof: ProcessBoundaryProofV2,
    consumer: Any,
    *,
    close_before_admission: bool = False,
) -> tuple[ProductRunner, Any, Any, Any, Any]:
    runner = object.__new__(ProductRunner)
    attempt = SimpleNamespace(attempt_id="attempt.test")
    invocation = SimpleNamespace(
        phase="DISPATCHED",
        plan=SimpleNamespace(live_actions="NONE"),
    )
    head = SimpleNamespace(task=SimpleNamespace(state="RECOVERING"))
    scope = object()

    async def load_bundle(_scope: object) -> object:
        return SimpleNamespace(bundle=SimpleNamespace(attempts=(attempt,)))

    async def load_invocation(_scope: object, _attempt_id: str) -> object:
        return invocation

    async def prove_boundary(_scope: object, _attempt: object, _invocation: object) -> object:
        assert gate._admission_lease is None
        if close_before_admission:
            await gate.close_admission(gate.generation)
        return proof

    async def live_entries(*_args: object) -> tuple[()]:
        raise _AfterConsumer

    setattr(runner, "_boundary_v2", object())
    setattr(runner, "_boundary_context", object())
    setattr(runner, "_boundary_proof_consumer_v2", consumer)
    setattr(runner, "_process_use_generation", gate.generation)
    setattr(runner, "_automatic_fixed_fake_boundary", False)
    setattr(runner, "_bundle", load_bundle)
    setattr(runner, "_invocation", load_invocation)
    setattr(runner, "_prove_boundary_v2", prove_boundary)
    setattr(runner, "_process_boundary_request_v2", lambda *_args: request)
    setattr(
        runner,
        "_valid_process_boundary_proof_v2",
        lambda candidate, _request: candidate is proof,
    )
    setattr(runner, "_live_entries", live_entries)
    return runner, object(), head, scope, invocation


@pytest.mark.asyncio
async def test_consumer_runs_under_admission_before_attempt_journal_read() -> None:
    gate = ProductProcessUseGate("generation.test")
    request = object()
    proof = cast(ProcessBoundaryProofV2, SimpleNamespace(empty=True, detail="verified"))
    events: list[str] = []

    async def consume(candidate_request: object, candidate_proof: object) -> bool:
        assert candidate_request is request
        assert candidate_proof is proof
        assert gate._active_lease is gate._admission_lease
        assert gate._admission_task is asyncio.current_task()
        events.append("consume")
        return True

    runner, key, head, scope, invocation = _recovery_runner(gate, request, proof, consume)
    async with gate.use(gate.generation) as lease:
        with pytest.raises(_AfterConsumer):
            await runner._recover_attempt(
                key,
                head,
                scope,
                "attempt.test",
                invocation,
                "RECOVERING",
                lease,
            )
    assert events == ["consume"]
    assert gate._active_lease is None
    assert gate._admission_lease is None


@pytest.mark.asyncio
async def test_consumer_refusal_or_stop_closure_prevents_attempt_journal_read() -> None:
    gate = ProductProcessUseGate("generation.test")
    request = object()
    proof = cast(ProcessBoundaryProofV2, SimpleNamespace(empty=True, detail="verified"))
    consumer_calls: list[object] = []

    async def refuse(candidate_request: object, candidate_proof: object) -> bool:
        assert gate._active_lease is gate._admission_lease
        consumer_calls.append(candidate_request)
        return candidate_proof is not proof

    runner, key, head, scope, invocation = _recovery_runner(gate, request, proof, refuse)
    async with gate.use(gate.generation) as lease:
        result = await runner._recover_attempt(
            key,
            head,
            scope,
            "attempt.test",
            invocation,
            "RECOVERING",
            lease,
        )
    assert result.outcome is not None and result.outcome.status == "RECOVERING"
    assert consumer_calls == [request]
    assert gate._active_lease is None
    assert gate._admission_lease is None

    stop_gate = ProductProcessUseGate("generation.stop")
    stop_calls: list[object] = []

    async def consume_after_stop(candidate_request: object, _candidate_proof: object) -> bool:
        stop_calls.append(candidate_request)
        return True

    runner, key, head, scope, invocation = _recovery_runner(
        stop_gate, request, proof, consume_after_stop, close_before_admission=True
    )
    async with stop_gate.use(stop_gate.generation) as lease:
        result = await runner._recover_attempt(
            key,
            head,
            scope,
            "attempt.test",
            invocation,
            "RECOVERING",
            lease,
        )
    assert result.outcome is not None and result.outcome.status == "RECOVERING"
    assert stop_calls == []
    assert stop_gate._active_lease is None
    assert stop_gate._admission_lease is None


@pytest.mark.asyncio
async def test_consumer_exception_refuses_attempt_recovery() -> None:
    gate = ProductProcessUseGate("generation.error")
    request = object()
    proof = cast(ProcessBoundaryProofV2, SimpleNamespace(empty=True, detail="verified"))

    async def consume(_request: object, _proof: object) -> bool:
        assert gate._active_lease is gate._admission_lease
        raise RuntimeError("injected issuer refusal")

    runner, key, head, scope, invocation = _recovery_runner(gate, request, proof, consume)
    async with gate.use(gate.generation) as lease:
        result = await runner._recover_attempt(
            key,
            head,
            scope,
            "attempt.test",
            invocation,
            "RECOVERING",
            lease,
        )
    assert result.outcome is not None and result.outcome.status == "RECOVERING"
    assert gate._active_lease is None
    assert gate._admission_lease is None


@pytest.mark.asyncio
async def test_explicit_reconciliation_consumes_candidate_under_admission() -> None:
    gate = ProductProcessUseGate("generation.reconcile")
    request = object()
    proof = cast(ProcessBoundaryProofV2, SimpleNamespace(empty=True, detail="verified"))
    runner = object.__new__(ProductRunner)
    scope = object()
    attempt = SimpleNamespace(attempt_id="attempt.test")
    invocation = SimpleNamespace(plan=SimpleNamespace())
    head = SimpleNamespace(current_run=scope)
    events: list[str] = []

    async def consume(candidate_request: object, candidate_proof: object) -> bool:
        assert candidate_request is request
        assert candidate_proof is proof
        assert gate._active_lease is gate._admission_lease
        assert gate._admission_task is asyncio.current_task()
        events.append("consume")
        return True

    async def load_head(_key: object) -> object:
        return head

    async def load_bundle(_scope: object) -> object:
        return SimpleNamespace(bundle=SimpleNamespace(attempts=(attempt,)))

    async def load_invocation(_scope: object, _attempt_id: str) -> object:
        return invocation

    async def live_entries(*_args: object) -> tuple[()]:
        return ()

    async def reconcile(*_args: object, **_kwargs: object) -> object:
        events.append("write")
        raise _AfterConsumer

    setattr(runner, "_boundary_v2", object())
    setattr(runner, "_boundary_context", object())
    setattr(runner, "_boundary_proof_consumer_v2", consume)
    setattr(runner, "_head", load_head)
    setattr(runner, "_bundle", load_bundle)
    setattr(runner, "_invocation", load_invocation)
    setattr(runner, "_process_boundary_request_v2", lambda *_args: request)
    setattr(
        runner,
        "_valid_process_boundary_proof_v2",
        lambda candidate, _request: candidate is proof,
    )
    setattr(runner, "_live_entries", live_entries)
    setattr(runner, "_require_journal_rows", lambda *_args: None)
    setattr(runner, "_reconcile_locked", reconcile)

    async with gate.use(gate.generation) as lease:
        async with lease.admission(gate.generation):
            with pytest.raises(_AfterConsumer):
                await runner._reconcile_attempt_proven_locked(
                    cast(Any, object()),
                    "attempt.test",
                    actor_kind="USER",
                    actor_id="user.owner",
                    reason="checked",
                    confining_rules=(),
                    typed_proof=proof,
                )
    assert events == ["consume", "write"]
    assert gate._active_lease is None
    assert gate._admission_lease is None


def test_consumer_configuration_requires_typed_boundary_and_generation_gate(
    tmp_path: Any,
) -> None:
    arguments: dict[str, Any] = {
        "state_root": tmp_path,
        "project_id": "project.test",
        "role_id": "role.test",
        "configuration_store": None,
        "execution_store": None,
        "invocation_store": None,
        "content_store": None,
        "task_store": None,
        "catalog": None,
        "workspaces": None,
        "adapter_factory": None,
        "quota_observer": None,
    }

    async def boundary(_request: Any) -> Any:
        return None

    async def consume(_request: Any, _proof: Any) -> bool:
        return True

    with pytest.raises(RunnerRefused, match="requires a typed process boundary"):
        ProductRunner(**arguments, process_boundary_proof_consumer_v2=consume)

    with pytest.raises(RunnerRefused, match="requires a generation process-use lease"):
        ProductRunner(
            **arguments,
            process_boundary_v2=boundary,
            process_boundary_context=cast(Any, object()),
            process_boundary_proof_consumer_v2=consume,
        )
