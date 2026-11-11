from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_product_runtime_resource_factory import (
    PROJECTS,
    RUNTIME,
    _runtime_command,
    _startup_root,
)

from agent_harness.contracts import GlobalInstructionBundle
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskSnapshotBinding,
    open_existing_product_task_submission_service,
)
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import ProductRuntimeResourceFactory
from agent_harness.state.tasks import RunScope, TaskKey


def test_product_submission_survives_response_loss_and_reconciles_through_fixed_fake_owner(
    tmp_path: Path,
    request: pytest.FixtureRequest,
) -> None:
    root, start_command = _startup_root(tmp_path, command_id="command.m2-t1a.start")
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    quota = asyncio.run(resources.bindings[0].runner._observer("profile.fake"))
    assert quota.observation.availability == "UNKNOWN"
    project_id = PROJECTS[0]
    snapshot_id = "snapshot.m2-t1a"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.fake",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.m2-t1a",
            revision=1,
            text="Offline Product API owner integration.",
        ),
        snapshot_id=snapshot_id,
        created_at=datetime.now(UTC),
    )

    service = open_existing_product_task_submission_service(
        root,
        RUNTIME,
        snapshot_selector=PinnedProductTaskSnapshotSelector(
            (ProductTaskSnapshotBinding(project_id, 1, snapshot_id),)
        ),
    )
    app = create_app(None, port=8766, product_task_submission_service=service)
    request_body = {
        "client_request_id": "request.m2-t1a",
        "expected_project_revision": 1,
        "goal": "Prove durable Product submission reconciliation.",
        "acceptance_criteria": ["One Task and one initial Run are retained."],
        "constraints": ["Use the offline fixed fake provider only."],
    }
    controller = ProductRuntimeProcessController(root, RUNTIME)
    start_attempted = False
    stopped = False

    def stop_after_failure() -> None:
        nonlocal stopped
        if start_attempted and not stopped:
            cleanup = controller.stop(_runtime_command("command.m2-t1a.cleanup", "STOP", 1))
            assert cleanup.wait_status == "RESOLVED"
            assert cleanup.command is not None and cleanup.command.outcome == "SUCCEEDED"
            assert cleanup.child_exit_code == 0
            assert cleanup.inspection.lock_status == "AVAILABLE"
            stopped = True

    request.addfinalizer(stop_after_failure)

    class ResponseLoss:
        def __init__(self, application: Any) -> None:
            self.application = application
            self.lost = False

        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            dropping = (
                not self.lost
                and scope.get("method") == "POST"
                and scope.get("path") == f"/api/v1/product/projects/{project_id}/tasks"
            )
            buffered_response: list[Any] = []

            async def buffer_first_submission_response(message: Any) -> None:
                if (
                    dropping
                    and message.get("type") == "http.response.start"
                    and message.get("status") == 202
                ):
                    self.lost = True
                if self.lost and dropping:
                    buffered_response.append(message)
                    return
                await send(message)

            await self.application(scope, receive, buffer_first_submission_response)
            if buffered_response:
                raise OSError("simulated lost HTTP response after API commit")

    response_loss = ResponseLoss(app)
    with TestClient(
        response_loss,
        base_url="http://127.0.0.1:8766",
        headers={"X-Agent-Harness": "1"},
        raise_server_exceptions=True,
    ) as client:
        with pytest.raises(OSError, match="lost HTTP response"):
            client.post(f"/api/v1/product/projects/{project_id}/tasks", json=request_body)
        assert response_loss.lost
        delivery = resources.submissions.get_by_request(project_id, "request.m2-t1a")
        assert delivery is not None
        assert delivery.receipt.delivery_state == "QUEUED"
        assert delivery.receipt.snapshot_id == snapshot_id
        task_id = delivery.receipt.task_id

        retried = client.post(f"/api/v1/product/projects/{project_id}/tasks", json=request_body)
        assert retried.status_code == 202
        queued_receipt = retried.json()["task"]
        assert queued_receipt["task_id"] == task_id
        assert queued_receipt["snapshot_id"] == snapshot_id
        assert queued_receipt["delivery_state"] == "QUEUED"
        assert queued_receipt["task_state"] is None
        assert len(resources.submissions.list_queued(project_id, page_size=10).items) == 1

        start_attempted = True
        start_result = controller.start(start_command)
        assert start_result.wait_status == "RESOLVED"
        assert start_result.command is not None
        assert start_result.command.outcome == "SUCCEEDED"
        owner = start_result.inspection.head.owner
        assert owner is not None and owner.execution_basis == "FIXED_FAKE_V1"

        deadline = time.monotonic() + 15
        reconciled_receipt: dict[str, Any] | None = None
        task_detail: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            current = client.post(f"/api/v1/product/projects/{project_id}/tasks", json=request_body)
            assert current.status_code == 202
            current_task = current.json()["task"]
            if current_task["delivery_state"] == "RECONCILED":
                reconciled_receipt = current_task
                detail_response = client.get(
                    f"/api/v1/product/projects/{project_id}/tasks/{task_id}"
                )
                if detail_response.status_code == 200:
                    task_detail = detail_response.json()
                    break
            time.sleep(0.05)

        assert reconciled_receipt is not None
        assert task_detail is not None
        assert reconciled_receipt["task_id"] == task_id
        assert reconciled_receipt["snapshot_id"] == snapshot_id
        assert reconciled_receipt["delivery_state"] == "RECONCILED"
        assert reconciled_receipt["task_state"] is None
        assert task_detail["task"]["project_id"] == project_id
        assert task_detail["task"]["task_id"] == task_id
        assert task_detail["task"]["snapshot_id"] == snapshot_id
        assert task_detail["task"]["state"] in {"PENDING", "RUNNING", "WAITING_FOR_QUOTA"}
        assert task_detail["current_run"]["run_id"] == "run.1"

        page = client.get(f"/api/v1/product/projects/{project_id}/tasks?limit=10")
        assert page.status_code == 200
        assert [item["task_id"] for item in page.json()["tasks"]] == [task_id]
        assert task_detail["evidence"]["current_run_storage_revision"] is not None

        stored_task = resources.tasks.get_task(TaskKey(project_id=project_id, task_id=task_id))
        assert stored_task is not None
        assert task_detail["task"]["state"] == stored_task.task.state
        bundle = resources.execution.get_run_bundle(
            RunScope(project_id=project_id, task_id=task_id, run_id="run.1")
        )
        assert bundle is not None
        assert task_detail["current_run"]["state"] == bundle.bundle.run.state
        assert bundle.bundle.task.snapshot_id == snapshot_id
        assert bundle.bundle.run.snapshot_id == snapshot_id
        assert bundle.bundle.task.project_id == project_id
        assert bundle.bundle.task.task_id == task_id
        task_page = resources.tasks.list_project_tasks(project_id, after=None, page_size=10)
        assert len(task_page.items) == 1
        assert bundle.bundle.attempts == ()
        retained = resources.submissions.get_by_request(project_id, "request.m2-t1a")
        assert retained is not None and retained.receipt.delivery_state == "RECONCILED"
        assert len(resources.submissions.list_queued(project_id, page_size=10).items) == 0

        stop_command = _runtime_command("command.m2-t1a.stop", "STOP", 1)
        stop_result = controller.stop(stop_command)
        assert stop_result.wait_status == "RESOLVED"
        assert stop_result.command is not None
        assert stop_result.command.outcome == "SUCCEEDED"
        assert stop_result.command.runtime_state == "STOPPED"
        assert stop_result.child_exit_code == 0
        assert stop_result.inspection.lock_status == "AVAILABLE"
        stopped = True

    assert start_attempted and stopped
    lock = LocalOwnerLock(root)
    acquired = lock.acquire()
    acquired.close()
