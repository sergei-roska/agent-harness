from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from product_runner_support import PROJECT, RunnerEnv, make_env, submit

from agent_harness.contracts import ProductTaskResumeRequest
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import RecoveryOutcome, RunnerBusy, RunnerRefused
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.state import (
    ProductTaskResumeBaseline,
    SQLiteProductTaskResumeStore,
    TaskKey,
)


def resume_store(env: RunnerEnv) -> SQLiteProductTaskResumeStore:
    return SQLiteProductTaskResumeStore.initialize(env.root / "product-task-resumes.sqlite")


def register(store: SQLiteProductTaskResumeStore, *, task_id: str = "task.one") -> Any:
    request = ProductTaskResumeRequest(
        project_id=PROJECT,
        task_id=task_id,
        client_request_id="resume.request.1",
    )
    return store.register(request.canonical_request_json.encode("ascii"))


def runner_with_gate(env: RunnerEnv, gate: ProductProcessUseGate) -> ProductRunner:
    return env.new_runner(process_use_gate=gate, process_use_generation=gate.generation)


@pytest.mark.asyncio
async def test_forward_delivery_records_admission_before_visit_and_reuses_one_lock_and_lease(
    tmp_path: Path,
) -> None:
    import agent_harness.core.product_runner as product_runner_module

    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    gate = ProductProcessUseGate("3")
    runner = runner_with_gate(env, gate)
    observed: list[tuple[bool, bool]] = []

    def factory(context: Any) -> Any:
        claims = store.list_claims(PROJECT, key.task_id, stored.request.client_request_id)
        active_lock = any(
            state.key == key and state.owner_task is __import__("asyncio").current_task()
            for state in product_runner_module._PRODUCT_TASK_LOCK_CAPABILITIES.values()
        )
        observed.append((bool(claims.items), gate._active_lease is not None and active_lock))
        return env.scripted(write={"resume.txt": "visited\n"})(context)

    env.factory_queue.append(factory)
    result = await runner.deliver_resume_request(
        stored, key, store, runtime_id="runtime.resume", owner_generation=3
    )

    assert result.status == "DELIVERED"
    assert result.claim is not None
    assert [event.event_kind for event in result.claim.events] == ["ADMITTED", "DELIVERED"]
    assert result.claim.events[1].outcome == "FORWARD_VISIT"
    assert result.claim.events[1].evidence_sha256 is not None
    assert len(result.claim.claim_id) <= 64
    assert all(len(event.event_id) <= 64 for event in result.claim.events)
    assert result.claim.claim_id == runner._digest_id(
        "rc",
        {
            "project_id": key.project_id,
            "task_id": key.task_id,
            "client_request_id": stored.request.client_request_id,
            "runtime_id": "runtime.resume",
            "generation": 3,
            "baseline": result.claim.baseline.model_dump(mode="json", warnings=False),
        },
    )
    assert len(result.claim.events[0].event_id) <= 64
    assert result.claim.events[1].event_id == runner._digest_id(
        "re", {"claim_id": result.claim.claim_id, "kind": "DELIVERED"}
    )
    assert observed == [(True, True)]
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_recovering_result_records_only_recovery_delivery(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    gate = ProductProcessUseGate("4")
    runner = runner_with_gate(env, gate)
    calls: list[str] = []

    async def recovering(_key: TaskKey, _lease: Any) -> RecoveryOutcome:
        calls.append("recover")
        return RecoveryOutcome(status="RECOVERING", task_state=env.head().task.state)

    async def forbidden_run(*_args: Any, **_kwargs: Any) -> Any:
        calls.append("run")
        raise AssertionError("recovery-only delivery must not enter the forward path")

    monkeypatch.setattr(runner, "_recover_only_locked", recovering)
    monkeypatch.setattr(runner, "_run_locked", forbidden_run)

    result = await runner.deliver_resume_request(
        stored, key, store, runtime_id="runtime.resume", owner_generation=4
    )

    assert result.status == "RECOVERY_PARKED"
    assert result.claim is not None
    assert len(result.claim.events) == 1
    assert result.claim.events[0].event_kind == "DELIVERED"
    assert result.claim.events[0].outcome == "RECOVERY_PARKED"
    assert result.claim.events[0].evidence_sha256 is not None
    assert len(result.claim.claim_id) <= 64
    assert len(result.claim.events[0].event_id) <= 64
    assert calls == ["recover"]


@pytest.mark.asyncio
async def test_closed_process_use_gate_does_no_recovery_or_claim(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    gate = ProductProcessUseGate("5")
    await gate.close_admission(gate.generation)
    runner = runner_with_gate(env, gate)

    result = await runner.deliver_resume_request(
        stored, key, store, runtime_id="runtime.resume", owner_generation=5
    )

    assert result.status == "DEFERRED"
    assert result.reason == "PROCESS_USE_CLOSED"
    assert not store.list_claims(PROJECT, key.task_id, stored.request.client_request_id).items


@pytest.mark.asyncio
async def test_stop_during_recovery_leaves_request_queued_without_forward_work(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    gate = ProductProcessUseGate("9")
    runner = runner_with_gate(env, gate)

    async def stop_during_recovery(_key: TaskKey, _lease: Any) -> RecoveryOutcome:
        await gate.close_admission(gate.generation)
        return RecoveryOutcome(status="READY", task_state=env.head().task.state)

    monkeypatch.setattr(runner, "_recover_only_locked", stop_during_recovery)
    result = await runner.deliver_resume_request(
        stored, key, store, runtime_id="runtime.resume", owner_generation=9
    )

    assert result.status == "DEFERRED"
    assert result.reason == "PROCESS_USE_CLOSED"
    assert not store.list_claims(PROJECT, key.task_id, stored.request.client_request_id).items
    current = store.get_by_identity(PROJECT, key.task_id, stored.request.client_request_id)
    assert current is not None and current.receipt.delivery_state == "QUEUED"


@pytest.mark.asyncio
async def test_prior_claim_is_deferred_without_recovery_or_new_claim(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    head = env.head()
    assert head.current_run is not None
    run = env.execution_store.get_run_bundle(head.current_run)
    assert run is not None
    store.admit_claim(
        PROJECT,
        key.task_id,
        stored.request.client_request_id,
        claim_id="claim.prior",
        runtime_id="runtime.old",
        generation=2,
        baseline=ProductTaskResumeBaseline(
            task_revision=head.storage_revision,
            run_scope=head.current_run,
            run_revision=run.storage_revision,
        ),
    )
    projected = store.get_by_identity(PROJECT, key.task_id, stored.request.client_request_id)
    assert projected is not None
    assert projected.receipt.delivery_state == "QUEUED"
    assert projected.receipt.latest_claim_event_kind == "ADMITTED"
    gate = ProductProcessUseGate("6")
    runner = runner_with_gate(env, gate)

    async def forbidden_recovery(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("prior claims must be deferred before recovery")

    runner._recover_only_locked = forbidden_recovery  # type: ignore[method-assign]
    result = await runner.deliver_resume_request(
        projected, key, store, runtime_id="runtime.resume", owner_generation=6
    )

    assert result.status == "DEFERRED"
    assert result.reason == "PRIOR_CLAIM_REQUIRES_RECONCILIATION"
    claims = store.list_claims(PROJECT, key.task_id, stored.request.client_request_id)
    assert len(claims.items) == 1


@pytest.mark.asyncio
async def test_request_task_scope_is_exact_and_lock_busy_is_preserved(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    gate = ProductProcessUseGate("7")
    runner = runner_with_gate(env, gate)
    wrong_key = TaskKey(project_id=PROJECT, task_id="task.other")
    with pytest.raises(RunnerRefused, match="scope"):
        await runner.deliver_resume_request(
            stored, wrong_key, store, runtime_id="runtime.resume", owner_generation=7
        )

    with runner._lock(key):
        with pytest.raises(RunnerBusy):
            await runner.deliver_resume_request(
                stored, key, store, runtime_id="runtime.resume", owner_generation=7
            )


@pytest.mark.asyncio
async def test_request_no_longer_queued_is_deferred_without_work(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    stored = register(store)
    gate = ProductProcessUseGate("8")
    runner = runner_with_gate(env, gate)
    # A stale caller object is refused before Task recovery and cannot cause another visit.
    changed = stored.model_copy(
        update={"receipt": stored.receipt.model_copy(update={"delivery_state": "DELIVERED"})}
    )
    with pytest.raises(RunnerRefused):
        await runner.deliver_resume_request(
            changed, key, store, runtime_id="runtime.resume", owner_generation=8
        )


@pytest.mark.asyncio
async def test_terminal_request_projection_refuses_stale_queued_candidate(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    gate = ProductProcessUseGate("10")
    runner = runner_with_gate(env, gate)
    env.factory_queue.append(env.scripted(write={"resume.txt": "visited\n"}))

    delivered = await runner.deliver_resume_request(
        queued, key, store, runtime_id="runtime.resume", owner_generation=10
    )
    assert delivered.status == "DELIVERED"
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None and current.receipt.delivery_state == "DELIVERED"
    assert current.receipt.latest_claim_event_kind == "DELIVERED"
    claim_count = len(
        store.list_claims(PROJECT, key.task_id, queued.request.client_request_id).items
    )

    async def forbidden_recovery(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("terminal request must be rejected before recovery")

    monkeypatch.setattr(runner, "_recover_only_locked", forbidden_recovery)
    stale = await runner.deliver_resume_request(
        queued, key, store, runtime_id="runtime.resume", owner_generation=10
    )

    assert stale.status == "DEFERRED"
    assert stale.reason == "REQUEST_NOT_QUEUED"
    assert (
        len(store.list_claims(PROJECT, key.task_id, queued.request.client_request_id).items)
        == claim_count
    )
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_stop_after_forward_settles_retains_admitted_claim_and_releases_lease(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    gate = ProductProcessUseGate("11")
    runner = runner_with_gate(env, gate)
    env.factory_queue.append(env.scripted(write={"resume.txt": "visited\n"}))
    original_run = runner._run_locked

    async def stop_after_forward(run_key: TaskKey, cancellation: Any, lease: Any = None) -> Any:
        outcome = await original_run(run_key, cancellation, lease)
        await gate.close_admission(gate.generation)
        return outcome

    monkeypatch.setattr(runner, "_run_locked", stop_after_forward)
    result = await runner.deliver_resume_request(
        queued, key, store, runtime_id="runtime.resume", owner_generation=11
    )

    assert result.status == "DEFERRED"
    assert result.reason == "PROCESS_USE_CLOSED"
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None
    assert current.receipt.delivery_state == "QUEUED"
    assert current.receipt.latest_claim_event_kind == "ADMITTED"
    claims = store.list_claims(PROJECT, key.task_id, queued.request.client_request_id)
    assert len(claims.items) == 1
    assert claims.items[0].latest_event_kind == "ADMITTED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_forward_exception_retains_admitted_claim_and_releases_lease(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    gate = ProductProcessUseGate("12")
    runner = runner_with_gate(env, gate)

    async def fail_after_admission(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("bounded fake failure")

    monkeypatch.setattr(runner, "_run_locked", fail_after_admission)
    with pytest.raises(RuntimeError, match="bounded fake failure"):
        await runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=12
        )

    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None
    assert current.receipt.delivery_state == "QUEUED"
    assert current.receipt.latest_claim_event_kind == "ADMITTED"
    claims = store.list_claims(PROJECT, key.task_id, queued.request.client_request_id)
    assert len(claims.items) == 1
    assert claims.items[0].latest_event_kind == "ADMITTED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_baseline_retains_exact_present_invocation_digest(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    env.factory_queue.append(env.scripted(write={"resume.txt": "completed before resume\n"}))
    assert (await env.runner.run(key)).status == "WAITING_FOR_APPROVAL"
    bundle = env.bundle()
    assert len(bundle.attempts) == 1
    attempt = bundle.attempts[0]
    invocation = env.invocation_store.get_invocation_for_attempt(
        bundle.run.scope, attempt.attempt_id
    )
    assert invocation is not None

    store = resume_store(env)
    queued = register(store)
    gate = ProductProcessUseGate("13")
    runner = runner_with_gate(env, gate)
    result = await runner.deliver_resume_request(
        queued, key, store, runtime_id="runtime.resume", owner_generation=13
    )

    assert result.status == "DELIVERED"
    assert result.claim is not None
    assert len(result.claim.baseline.attempts) == 1
    observation = result.claim.baseline.attempts[0]
    assert observation.attempt_id == attempt.attempt_id
    assert observation.invocation_key == invocation.key
    assert observation.invocation_observation == "PRESENT"
    assert observation.invocation_sha256 == runner._resume_evidence_digest(
        invocation.model_dump(mode="json", warnings=False)
    )
