from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agent_harness.contracts import ProductTaskResumeRequest, RunScope
from agent_harness.core.product_runner import (
    ProductTaskResumeDeliveryResult,
    ProductTaskResumeReconciliationResult,
)
from agent_harness.runtime.product_task_resume_reconciliation import (
    ProductTaskResumeReconciler,
)
from agent_harness.state import (
    ProductTaskResumeBaseline,
    ProductTaskResumeClaimEventDraft,
    ProductTaskResumeStore,
    SQLiteProductTaskResumeStore,
    StoredProductTaskResumeRequest,
    TaskKey,
)


class _Runner:
    project_id = "project.one"

    def __init__(self, store: SQLiteProductTaskResumeStore) -> None:
        self.store = store
        self.deliveries: list[str] = []
        self.reconciliations: list[str] = []

    async def deliver_resume_request(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        **kwargs: Any,
    ) -> ProductTaskResumeDeliveryResult:
        assert resume_store is self.store
        self.deliveries.append(request.request.client_request_id)
        claim = resume_store.admit_claim(
            key.project_id,
            key.task_id,
            request.request.client_request_id,
            claim_id=f"claim.next.{request.request.client_request_id}",
            runtime_id=kwargs["runtime_id"],
            generation=kwargs["owner_generation"],
            baseline=ProductTaskResumeBaseline(task_revision=1),
        )
        resume_store.record_claim_event(
            key.project_id,
            key.task_id,
            request.request.client_request_id,
            claim.claim_id,
            ProductTaskResumeClaimEventDraft(
                event_id=f"event.delivered.{request.request.client_request_id}",
                event_kind="DELIVERED",
                recorded_at=datetime.now(UTC),
                outcome="FORWARD_VISIT",
                task_revision=1,
                evidence_sha256="b" * 64,
            ),
        )
        return ProductTaskResumeDeliveryResult(status="DELIVERED")

    async def reconcile_resume_claim(
        self,
        request: StoredProductTaskResumeRequest,
        key: TaskKey,
        resume_store: ProductTaskResumeStore,
        **kwargs: Any,
    ) -> ProductTaskResumeReconciliationResult:
        assert resume_store is self.store
        self.reconciliations.append(request.request.client_request_id)
        claim_id = request.receipt.latest_claim_id
        assert claim_id is not None
        event = ProductTaskResumeClaimEventDraft(
            event_id="event.no-dispatch",
            event_kind="NO_DISPATCH",
            recorded_at=datetime.now(UTC),
            outcome="PRE_DISPATCH_ABSENT",
            task_revision=1,
            run_scope=RunScope(project_id="project.one", task_id="task.one", run_id="run.one"),
            run_revision=1,
            evidence_sha256="a" * 64,
        )
        claim = resume_store.record_claim_event(
            "project.one", "task.one", request.request.client_request_id, claim_id, event
        )
        return ProductTaskResumeReconciliationResult(status="NO_DISPATCH", claim=claim)

    async def complete_drained_resume_claim(
        self,
        _request: StoredProductTaskResumeRequest,
        _key: TaskKey,
        _resume_store: ProductTaskResumeStore,
        *,
        runtime_id: str,
        owner_generation: int,
    ) -> ProductTaskResumeReconciliationResult:
        assert runtime_id == "runtime.one" and owner_generation >= 1
        raise AssertionError("the passive resume reconciler must not complete active claims")


def _request(store: SQLiteProductTaskResumeStore) -> StoredProductTaskResumeRequest:
    request = ProductTaskResumeRequest(
        project_id="project.one",
        task_id="task.one",
        client_request_id="request.one",
    )
    return store.register(request.canonical_request_json.encode("ascii"))


def _reconciler(
    store: SQLiteProductTaskResumeStore, runner: _Runner
) -> ProductTaskResumeReconciler:
    return ProductTaskResumeReconciler(
        project_id="project.one",
        resume_store=store,
        runner=runner,
        runtime_id="runtime.one",
        owner_generation=2,
    )


@pytest.mark.asyncio
async def test_owner_delivers_one_queued_resume_request(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    _request(store)
    runner = _Runner(store)

    outcome = await _reconciler(store, runner).deliver_one()

    assert outcome.status == "DELIVERED"
    assert (outcome.project_id, outcome.task_id, outcome.request_id) == (
        "project.one",
        "task.one",
        "request.one",
    )
    assert runner.deliveries == ["request.one"]
    assert runner.reconciliations == []


@pytest.mark.asyncio
async def test_owner_reconciles_admitted_claim_before_later_delivery(tmp_path: Path) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    queued = _request(store)
    store.register(
        ProductTaskResumeRequest(
            project_id="project.one",
            task_id="task.two",
            client_request_id="request.two",
        ).canonical_request_json.encode("ascii")
    )
    store.admit_claim(
        "project.one",
        "task.one",
        "request.one",
        claim_id="claim.previous",
        runtime_id="runtime.one",
        generation=1,
        baseline=ProductTaskResumeBaseline(task_revision=1),
    )
    runner = _Runner(store)
    reconciler = _reconciler(store, runner)

    recovery_turn = await reconciler.deliver_one()
    assert recovery_turn.status == "RECONCILED"
    assert recovery_turn.detail == "NO_DISPATCH"
    assert runner.reconciliations == ["request.one"]
    assert runner.deliveries == []

    next_turn = await reconciler.deliver_one()
    assert next_turn.status == "DELIVERED"
    assert runner.deliveries == ["request.one"]
    current = store.get_by_identity("project.one", "task.one", "request.one")
    assert current is not None
    assert current.receipt.latest_claim_event_kind == "DELIVERED"
    assert current.receipt.latest_claim_id != queued.receipt.latest_claim_id

    later_request = await reconciler.deliver_one()
    assert later_request.status == "DELIVERED"
    assert runner.deliveries == ["request.one", "request.two"]


@pytest.mark.asyncio
async def test_owner_scans_past_terminal_request_page_before_delivering_queued_request(
    tmp_path: Path,
) -> None:
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "resumes.sqlite")
    for sequence in range(256):
        task_id = f"task.terminal.{sequence}"
        request_id = f"request.terminal.{sequence}"
        store.register(
            ProductTaskResumeRequest(
                project_id="project.one",
                task_id=task_id,
                client_request_id=request_id,
            ).canonical_request_json.encode("ascii")
        )
        claim = store.admit_claim(
            "project.one",
            task_id,
            request_id,
            claim_id=f"claim.terminal.{sequence}",
            runtime_id="runtime.one",
            generation=1,
            baseline=ProductTaskResumeBaseline(task_revision=1),
        )
        store.record_claim_event(
            "project.one",
            task_id,
            request_id,
            claim.claim_id,
            ProductTaskResumeClaimEventDraft(
                event_id=f"event.terminal.{sequence}",
                event_kind="UNRESOLVED",
                recorded_at=datetime.now(UTC),
                outcome="JOURNAL_UNAVAILABLE",
            ),
        )
    _request(store)
    runner = _Runner(store)
    reconciler = _reconciler(store, runner)

    scan = await reconciler.deliver_one()
    assert scan.status == "SCANNING"
    assert runner.deliveries == []

    delivery = await reconciler.deliver_one()
    assert delivery.status == "DELIVERED"
    assert runner.deliveries == ["request.one"]

    store.register(
        ProductTaskResumeRequest(
            project_id="project.one",
            task_id="task.two",
            client_request_id="request.two",
        ).canonical_request_json.encode("ascii")
    )
    refreshed_scan = await reconciler.deliver_one()
    assert refreshed_scan.status == "SCANNING"
    assert runner.deliveries == ["request.one"]

    refreshed_delivery = await reconciler.deliver_one()
    assert refreshed_delivery.status == "DELIVERED"
    assert runner.deliveries == ["request.one", "request.two"]
