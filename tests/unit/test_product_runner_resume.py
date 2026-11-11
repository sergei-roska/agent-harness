from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from product_runner_support import PROJECT, RunnerEnv, make_env, submit
from recovery_support import Crash, ProcessDied, crash_on

from agent_harness.contracts import ExecutionBundle, ProductTaskResumeRequest
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import (
    BoundaryProof,
    RecoveryOutcome,
    RunnerBusy,
    RunnerConflict,
    RunnerRefused,
)
from agent_harness.runtime.product_process_use_gate import ProductProcessUseGate
from agent_harness.state import (
    ExecutionWriteReceipt,
    ExecutionWriteRequest,
    ProductTaskResumeBaseline,
    SQLiteProductTaskResumeStore,
    StoredExecutionBundle,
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


def append_tampered_attempt_finish(env: RunnerEnv, *, use_started_at: bool) -> None:
    stored = env.execution_store.get_run_bundle(env.bundle().run.scope)
    assert stored is not None
    attempt = stored.bundle.attempts[-1]
    assert attempt.finished_at is not None
    tampered_finished_at = attempt.started_at if use_started_at else attempt.created_at
    assert tampered_finished_at is not None
    assert tampered_finished_at != attempt.finished_at
    attempt_data = attempt.model_dump(mode="python")
    attempt_data["finished_at"] = tampered_finished_at
    attempt_data["updated_at"] = max(attempt.updated_at, tampered_finished_at)
    bundle_data = stored.bundle.model_dump(mode="python")
    bundle_data["attempts"] = (
        *bundle_data["attempts"][:-1],
        attempt_data,
    )
    tampered_bundle = ExecutionBundle.model_validate(bundle_data)
    database = env.root / "execution.sqlite"
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT write_id, storage_revision, request_json, receipt_json "
            "FROM write_receipts WHERE project_id=? AND task_id=? AND run_id=? "
            "AND storage_revision=?",
            (
                stored.scope.project_id,
                stored.scope.task_id,
                stored.scope.run_id,
                stored.storage_revision,
            ),
        ).fetchone()
        assert row is not None
        request = ExecutionWriteRequest.model_validate_json(row[2])
        receipt = ExecutionWriteReceipt.model_validate_json(row[3])
        assert request.bundle == receipt.stored.bundle == stored.bundle
        write_id = f"test.resume.tampered.{stored.storage_revision + 1}"
        tampered_request = ExecutionWriteRequest(
            write_id=write_id,
            bundle=tampered_bundle,
            expected_revision=stored.storage_revision,
        )
        tampered_receipt = ExecutionWriteReceipt(
            write_id=write_id,
            stored=StoredExecutionBundle(
                storage_revision=stored.storage_revision + 1,
                bundle=tampered_bundle,
            ),
            committed_at=receipt.committed_at,
        )
        connection.execute(
            "INSERT INTO write_receipts(project_id, task_id, run_id, write_id, "
            "storage_revision, request_json, receipt_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                stored.scope.project_id,
                stored.scope.task_id,
                stored.scope.run_id,
                write_id,
                stored.storage_revision + 1,
                tampered_request.model_dump_json(),
                tampered_receipt.model_dump_json(),
            ),
        )
        connection.execute(
            "UPDATE run_heads SET storage_revision=?, write_id=? "
            "WHERE project_id=? AND task_id=? AND run_id=?",
            (
                stored.storage_revision + 1,
                write_id,
                stored.scope.project_id,
                stored.scope.task_id,
                stored.scope.run_id,
            ),
        )
    assert tampered_receipt.stored.bundle.attempts[-1].finished_at == tampered_finished_at


async def retain_admitted_claim(
    env: RunnerEnv,
    store: SQLiteProductTaskResumeStore,
    queued: Any,
    *,
    generation: int,
    runtime_id: str = "runtime.resume",
    monkeypatch: Any,
) -> tuple[ProductRunner, ProductProcessUseGate, Any]:
    key = env.key(queued.request.task_id)
    gate = ProductProcessUseGate(str(generation))
    runner = runner_with_gate(env, gate)

    async def interrupt_after_admission(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("injected interruption after ADMITTED")

    monkeypatch.setattr(runner, "_run_locked", interrupt_after_admission)
    with pytest.raises(RuntimeError, match="injected interruption"):
        await runner.deliver_resume_request(
            queued,
            key,
            store,
            runtime_id=runtime_id,
            owner_generation=generation,
        )
    retained = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert retained is not None
    assert retained.receipt.delivery_state == "QUEUED"
    assert retained.receipt.latest_claim_event_kind == "ADMITTED"
    return runner, gate, retained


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
            "previous_claim_id": None,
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


@pytest.mark.asyncio
async def test_unchanged_prior_claim_becomes_no_dispatch_then_allows_a_distinct_later_claim(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    _, _, retained = await retain_admitted_claim(
        env, store, queued, generation=20, monkeypatch=monkeypatch
    )
    gate = ProductProcessUseGate("21")
    runner = runner_with_gate(env, gate)

    async def forbidden_public_call(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("claim reconciliation must use only internal recovery")

    monkeypatch.setattr(runner, "run", forbidden_public_call)
    monkeypatch.setattr(runner, "recover", forbidden_public_call)
    monkeypatch.setattr(runner, "_run_locked", forbidden_public_call)
    first = await runner.reconcile_resume_claim(
        retained, key, store, runtime_id="runtime.resume", owner_generation=21
    )

    assert first.status == "NO_DISPATCH"
    assert first.claim is not None
    assert [event.event_kind for event in first.claim.events] == ["ADMITTED", "NO_DISPATCH"]
    assert first.claim.events[-1].outcome == "PRE_DISPATCH_ABSENT"
    assert first.claim.events[-1].evidence_sha256 is not None
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None and current.receipt.delivery_state == "QUEUED"
    claims_before = store.list_claims(PROJECT, key.task_id, queued.request.client_request_id)

    repeated = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=21
    )
    claims_after = store.list_claims(PROJECT, key.task_id, queued.request.client_request_id)
    assert repeated.status == "NO_DISPATCH"
    assert repeated.claim == first.claim
    assert claims_after.items == claims_before.items
    assert gate._active_lease is None

    env.factory_queue.append(env.scripted(write={"resume.txt": "later visit\n"}))
    later_runner = runner_with_gate(env, ProductProcessUseGate("21"))
    delivered = await later_runner.deliver_resume_request(
        current, key, store, runtime_id="runtime.resume", owner_generation=21
    )
    assert delivered.status == "DELIVERED"
    assert delivered.claim is not None
    assert delivered.claim.claim_id != first.claim.claim_id
    assert len(store.list_claims(PROJECT, key.task_id, queued.request.client_request_id).items) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("claim_generation", "runtime_id", "active_generation"),
    ((30, "runtime.resume", 30), (32, "runtime.resume", 31), (29, "runtime.other", 31)),
)
async def test_claim_generation_and_runtime_boundary_never_authorize_reconciliation(
    tmp_path: Path,
    monkeypatch: Any,
    claim_generation: int,
    runtime_id: str,
    active_generation: int,
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    head = env.head()
    assert head.current_run is not None
    run = env.execution_store.get_run_bundle(head.current_run)
    assert run is not None
    store.admit_claim(
        PROJECT,
        key.task_id,
        queued.request.client_request_id,
        claim_id="claim.boundary",
        runtime_id=runtime_id,
        generation=claim_generation,
        baseline=ProductTaskResumeBaseline(
            task_revision=head.storage_revision,
            run_scope=head.current_run,
            run_revision=run.storage_revision,
        ),
    )
    retained = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert retained is not None
    gate = ProductProcessUseGate(str(active_generation))
    runner = runner_with_gate(env, gate)

    async def forbidden_recovery(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("generation boundary must be checked before recovery")

    monkeypatch.setattr(runner, "_recover_only_locked", forbidden_recovery)
    result = await runner.reconcile_resume_claim(
        retained,
        key,
        store,
        runtime_id="runtime.resume",
        owner_generation=active_generation,
    )

    assert result.status == "DEFERRED"
    assert result.reason == "CLAIM_NOT_ABANDONED"
    claim = store.get_claim(
        PROJECT, key.task_id, queued.request.client_request_id, "claim.boundary"
    )
    assert claim is not None and claim.latest_event_kind == "ADMITTED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_missing_claim_identity_defers_without_recovery(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    gate = ProductProcessUseGate("33")
    runner = runner_with_gate(env, gate)

    async def forbidden_recovery(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("missing claim must defer before recovery")

    monkeypatch.setattr(runner, "_recover_only_locked", forbidden_recovery)
    result = await runner.reconcile_resume_claim(
        queued, key, store, runtime_id="runtime.resume", owner_generation=33
    )

    assert result.status == "DEFERRED"
    assert result.reason == "CLAIM_NOT_FOUND"
    assert not store.list_claims(PROJECT, key.task_id, queued.request.client_request_id).items


@pytest.mark.asyncio
async def test_mismatched_claim_identity_fails_closed_before_recovery(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    _, _, retained = await retain_admitted_claim(
        env, store, queued, generation=33, monkeypatch=monkeypatch
    )
    assert retained.receipt.latest_claim_id is not None
    exact = store.get_claim(
        PROJECT,
        key.task_id,
        queued.request.client_request_id,
        retained.receipt.latest_claim_id,
    )
    assert exact is not None
    foreign = exact.model_copy(update={"claim_id": "claim.foreign"})
    monkeypatch.setattr(store, "get_claim", lambda *_args, **_kwargs: foreign)
    gate = ProductProcessUseGate("34")
    runner = runner_with_gate(env, gate)

    async def forbidden_recovery(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("mismatched claim identity must fail before recovery")

    monkeypatch.setattr(runner, "_recover_only_locked", forbidden_recovery)
    with pytest.raises(RunnerConflict, match="claim projection"):
        await runner.reconcile_resume_claim(
            retained, key, store, runtime_id="runtime.resume", owner_generation=34
        )


@pytest.mark.asyncio
async def test_absent_new_attempt_is_proven_no_dispatch(tmp_path: Path, monkeypatch: Any) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("34")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted())
    crash_on(monkeypatch, env.invocation_store, "register_invocation")
    with pytest.raises(Crash):
        await old_runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=34
        )
    assert env.bundle().attempts[0].outcome == "PENDING"
    assert (
        env.invocation_store.get_invocation_for_attempt(
            env.bundle().run.scope, env.bundle().attempts[0].attempt_id
        )
        is None
    )
    retained = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert retained is not None

    gate = ProductProcessUseGate("35")
    runner = runner_with_gate(env, gate)
    result = await runner.reconcile_resume_claim(
        retained, key, store, runtime_id="runtime.resume", owner_generation=35
    )

    assert result.status == "NO_DISPATCH"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "PRE_DISPATCH_ABSENT"
    assert env.bundle().attempts[0].outcome == "PENDING"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_planned_invocation_requires_exact_lineage_and_empty_actions(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("36")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted())
    crash_on(monkeypatch, env.invocation_store, "mark_dispatched")
    with pytest.raises(Crash):
        await old_runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=36
        )
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None
    planned = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, env.bundle().attempts[0].attempt_id
    )
    assert planned is not None and planned.phase == "PLANNED"
    gate = ProductProcessUseGate("37")
    runner = runner_with_gate(env, gate)
    recovery_calls: list[str] = []

    async def ready_without_changes(_key: TaskKey, _lease: Any) -> RecoveryOutcome:
        recovery_calls.append("recovered")
        return RecoveryOutcome(status="READY", task_state=env.head().task.state)

    monkeypatch.setattr(runner, "_recover_only_locked", ready_without_changes)
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=37
    )

    assert result.status == "NO_DISPATCH"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "PRE_DISPATCH_PLANNED"
    assert recovery_calls == ["recovered"]
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_recovery_retires_planned_invocation_as_runner_not_started(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("38")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted())
    crash_on(monkeypatch, env.invocation_store, "mark_dispatched")
    with pytest.raises(Crash):
        await old_runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=38
        )
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None
    gate = ProductProcessUseGate("39")
    runner = runner_with_gate(env, gate)
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=39
    )

    assert result.status == "NO_DISPATCH"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "VERIFIED_NOT_STARTED"
    assert env.bundle().attempts[0].outcome == "FAILED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_dispatched_without_receipt_is_unresolved_when_boundary_is_unproven(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("40")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted(raise_error=ProcessDied()))
    with pytest.raises(ProcessDied):
        await old_runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=40
        )
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None
    dispatched = env.invocation_store.get_invocation_for_attempt(
        env.bundle().run.scope, env.bundle().attempts[0].attempt_id
    )
    assert dispatched is not None and dispatched.phase == "DISPATCHED"

    gate = ProductProcessUseGate("41")
    runner = runner_with_gate(env, gate)
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=41
    )

    assert result.status == "UNRESOLVED"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "DISPATCH_FENCED"
    terminal = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert terminal is not None and terminal.receipt.delivery_state == "UNRESOLVED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_recovery_ready_after_unknown_attempt_remains_unresolved(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("42")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted(raise_error=ProcessDied()))
    with pytest.raises(ProcessDied):
        await old_runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=42
        )
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None
    gate = ProductProcessUseGate("43")

    async def proven_empty(_profile_id: str) -> BoundaryProof:
        return BoundaryProof(empty=True)

    runner = env.new_runner(
        process_use_gate=gate,
        process_use_generation=gate.generation,
        process_boundary=proven_empty,
    )
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=43
    )

    assert result.status == "UNRESOLVED"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "DISPATCH_AMBIGUOUS"
    assert env.bundle().attempts[0].reconciliation is not None
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_settled_forward_visit_is_delivered_without_reentering_forward_path(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("44")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted(write={"resume.txt": "settled\n"}))
    original_run = old_runner._run_locked

    async def stop_after_settled(run_key: TaskKey, cancellation: Any, lease: Any = None) -> Any:
        outcome = await original_run(run_key, cancellation, lease)
        await old_gate.close_admission(old_gate.generation)
        return outcome

    monkeypatch.setattr(old_runner, "_run_locked", stop_after_settled)
    deferred = await old_runner.deliver_resume_request(
        queued, key, store, runtime_id="runtime.resume", owner_generation=44
    )
    assert deferred.status == "DEFERRED"
    assert deferred.reason == "PROCESS_USE_CLOSED"
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None and current.receipt.latest_claim_event_kind == "ADMITTED"
    assert env.head().task.state == "WAITING_FOR_APPROVAL"
    assert env.bundle().run.state == "RUNNING"
    gate = ProductProcessUseGate("45")
    runner = runner_with_gate(env, gate)

    async def forbidden_forward(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("claim reconciliation must not replay a settled visit")

    monkeypatch.setattr(runner, "_run_locked", forbidden_forward)
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=45
    )

    assert result.status == "DELIVERED"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "FORWARD_VISIT"
    assert len(env.bundle().attempts) == 1
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_tampered_settled_attempt_finish_cannot_prove_delivery(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("46")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted(write={"resume.txt": "settled\n"}))
    original_run = old_runner._run_locked

    async def stop_after_settled(run_key: TaskKey, cancellation: Any, lease: Any = None) -> Any:
        outcome = await original_run(run_key, cancellation, lease)
        await old_gate.close_admission(old_gate.generation)
        return outcome

    monkeypatch.setattr(old_runner, "_run_locked", stop_after_settled)
    deferred = await old_runner.deliver_resume_request(
        queued, key, store, runtime_id="runtime.resume", owner_generation=46
    )
    assert deferred.status == "DEFERRED"
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None and current.receipt.latest_claim_event_kind == "ADMITTED"
    attempt = env.bundle().attempts[-1]
    assert attempt.started_at is not None
    append_tampered_attempt_finish(env, use_started_at=True)

    gate = ProductProcessUseGate("47")
    runner = runner_with_gate(env, gate)
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=47
    )

    assert result.status == "UNRESOLVED"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "JOURNAL_UNAVAILABLE"
    assert result.claim.events[-1].event_kind == "UNRESOLVED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_tampered_not_started_attempt_finish_cannot_prove_no_dispatch(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    old_gate = ProductProcessUseGate("48")
    old_runner = runner_with_gate(env, old_gate)
    env.factory_queue.append(env.scripted())
    crash_on(monkeypatch, env.invocation_store, "mark_dispatched")
    with pytest.raises(Crash):
        await old_runner.deliver_resume_request(
            queued, key, store, runtime_id="runtime.resume", owner_generation=48
        )
    current = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert current is not None

    gate = ProductProcessUseGate("49")
    runner = runner_with_gate(env, gate)
    recover = runner._recover_only_locked

    async def recover_then_tamper(run_key: TaskKey, lease: Any) -> RecoveryOutcome:
        outcome = await recover(run_key, lease)
        assert outcome.status == "READY"
        assert env.bundle().attempts[-1].outcome == "FAILED"
        assert env.bundle().attempts[-1].started_at is None
        append_tampered_attempt_finish(env, use_started_at=False)
        return outcome

    monkeypatch.setattr(runner, "_recover_only_locked", recover_then_tamper)
    result = await runner.reconcile_resume_claim(
        current, key, store, runtime_id="runtime.resume", owner_generation=49
    )

    assert result.status == "UNRESOLVED"
    assert result.claim is not None
    assert result.claim.events[-1].outcome == "JOURNAL_UNAVAILABLE"
    assert result.claim.events[-1].event_kind == "UNRESOLVED"
    assert gate._active_lease is None


@pytest.mark.asyncio
async def test_stop_before_reconciliation_event_leaves_admitted_claim_unchanged(
    tmp_path: Path, monkeypatch: Any
) -> None:
    env = make_env(tmp_path)
    key = await submit(env)
    store = resume_store(env)
    queued = register(store)
    _, _, retained = await retain_admitted_claim(
        env, store, queued, generation=46, monkeypatch=monkeypatch
    )
    gate = ProductProcessUseGate("47")
    runner = runner_with_gate(env, gate)
    original_recovery = runner._recover_only_locked

    async def stop_after_recovery(run_key: TaskKey, lease: Any) -> RecoveryOutcome:
        outcome = await original_recovery(run_key, lease)
        await gate.close_admission(gate.generation)
        return outcome

    monkeypatch.setattr(runner, "_recover_only_locked", stop_after_recovery)
    result = await runner.reconcile_resume_claim(
        retained, key, store, runtime_id="runtime.resume", owner_generation=47
    )

    assert result.status == "DEFERRED"
    assert result.reason == "PROCESS_USE_CLOSED"
    unchanged = store.get_by_identity(PROJECT, key.task_id, queued.request.client_request_id)
    assert unchanged is not None
    assert unchanged.receipt.delivery_state == "QUEUED"
    assert unchanged.receipt.latest_claim_event_kind == "ADMITTED"
    claims = store.list_claims(PROJECT, key.task_id, queued.request.client_request_id)
    assert len(claims.items) == 1
    assert claims.items[0].latest_event_kind == "ADMITTED"
    assert gate._active_lease is None
