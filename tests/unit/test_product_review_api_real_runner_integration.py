from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from product_runner_support import PROJECT, ROLE, make_env, raw_git, reading, submit

from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskSnapshotBinding,
    ProductTaskSubmissionService,
)
from agent_harness.providers import FakeProviderAdapter


class _RealRunnerApiResources:
    def __init__(self, env: Any) -> None:
        self.configuration = env.configuration_store
        self.catalog = env.catalog
        self.submissions: Any = object()
        self.task_resumes: Any = object()
        self.task_cancellations: Any = object()
        self.tasks = env.task_store
        self.execution = env.execution_store
        self.artifacts = env.content_store
        self.bindings = (SimpleNamespace(project_id=PROJECT, role_id=ROLE, runner=env.runner),)
        self._snapshot = env.snapshot

    def validate(self) -> None:
        if self.configuration.get_snapshot(PROJECT, self._snapshot.snapshot_id) != self._snapshot:
            raise ValueError("the exact Product snapshot is unavailable")
        if self.catalog.get_provenance(PROJECT, self._snapshot.snapshot_id) is None:
            raise ValueError("the exact Product snapshot provenance is unavailable")


@pytest.mark.asyncio
async def test_real_product_runner_report_approval_api_closure_and_exact_replay(
    tmp_path: Path,
) -> None:
    env = make_env(
        tmp_path,
        profiles=("alpha",),
        default_reading=reading("AVAILABLE"),
    )
    adapters: list[FakeProviderAdapter] = []

    def fake_factory(context: Any) -> FakeProviderAdapter:
        del context
        adapter = FakeProviderAdapter(fixture_test_only=True, scenario="SUCCESS")
        adapters.append(adapter)
        return adapter

    env.runner = env.new_runner(adapter_factory=fake_factory)
    key = await submit(env)
    outcome = await env.runner.run(key)
    assert outcome.status == "WAITING_FOR_APPROVAL"
    assert len(adapters) == 1 and isinstance(adapters[0], FakeProviderAdapter)
    assert env.bundle().attempts[0].outcome == "SUCCEEDED"
    assert env.observer.calls == ["profile.alpha"]

    result_reference = env.head().task.result_artifact_refs[-1]
    result_record = env.execution_store.get_artifact(result_reference)
    assert result_record is not None
    resources = _RealRunnerApiResources(env)
    service = ProductTaskSubmissionService(
        resources,
        snapshot_selector=PinnedProductTaskSnapshotSelector(
            (ProductTaskSnapshotBinding(PROJECT, 1, env.snapshot.snapshot_id),)
        ),
    )
    app = create_app(None, port=8766, product_task_submission_service=service)
    task_path = f"/api/v1/product/projects/{PROJECT}/tasks/{key.task_id}"
    report_path = (
        f"{task_path}/review-report?run_id={result_reference.scope.run_id}"
        f"&artifact_id={result_reference.artifact_id}&sha256={result_record.content_sha256}"
    )
    review_path = f"{task_path}/review"

    with TestClient(
        app,
        base_url="http://127.0.0.1:8766",
        headers={"X-Agent-Harness": "1"},
    ) as client:
        report_response = client.get(report_path)
        assert report_response.status_code == 200
        report = report_response.json()
        assert report["target"]["run_id"] == result_reference.scope.run_id
        assert report["target"]["artifact_id"] == result_reference.artifact_id
        assert report["target"]["sha256"] == result_record.content_sha256
        assert report["report"]["project_id"] == PROJECT
        assert report["report"]["task_id"] == key.task_id
        report_head = report["report"]["head_commit_id"]
        review_body = {
            "decision": "APPROVED",
            "result_artifact_id": report["target"]["artifact_id"],
            "result_artifact_sha256": report["target"]["sha256"],
        }
        workspace = env.workspaces.resolve("task-workspace:task.one")
        assert env.workspaces.inspect(key.task_id).head_commit == report_head

        raw_git(workspace, "commit", "--allow-empty", "-m", "Move branch head after report.")
        moved_head_response = client.post(review_path, json=review_body)
        assert moved_head_response.status_code == 409
        assert moved_head_response.json()["error"]["code"] == "review_conflict"
        assert env.head().review is None
        raw_git(workspace, "reset", "--hard", report_head)

        accepted = client.post(review_path, json=review_body)
        assert accepted.status_code == 200
        accepted_body = accepted.json()
        assert accepted_body["review"]["decision"] == "APPROVED"
        assert accepted_body["review"]["task_state"] == "COMPLETED"
        assert accepted_body["review"]["result_artifact_id"] == result_reference.artifact_id
        assert accepted_body["review"]["result_artifact_sha256"] == result_record.content_sha256
        assert accepted_body["review"]["head_commit_id"] == report_head

        detail_response = client.get(task_path)
        assert detail_response.status_code == 200
        detail = detail_response.json()
        assert detail["task"]["state"] == "COMPLETED"
        assert detail["current_run"]["run_id"] == result_reference.scope.run_id
        assert detail["current_run"]["state"] == "COMPLETED"
        assert detail["review_target"] is None

        closed = env.task_store.get_task(key)
        closed_bundle = env.execution_store.get_run_bundle(result_reference.scope)
        assert closed is not None and closed.review is not None and closed.closure is not None
        assert closed.task.state == "COMPLETED"
        assert closed.review.decision == "APPROVED"
        assert closed.review.actor_id == "operator.local"
        assert closed.review.result_artifact == result_reference
        assert closed.review.result_artifact_sha256 == result_record.content_sha256
        assert closed.review.head_commit_id == report_head
        assert closed.closure.run_state == "COMPLETED"
        assert closed_bundle is not None
        assert closed.closure.run_storage_revision == closed_bundle.storage_revision
        assert closed_bundle.bundle.run.state == "COMPLETED"
        assert closed_bundle.bundle.task.runner_kind == "PRODUCT"
        assert closed_bundle.bundle.task.snapshot_id == env.snapshot.snapshot_id

        exact_retry = client.post(review_path, json=review_body)
        assert exact_retry.status_code == 200
        assert exact_retry.json() == accepted_body
        assert env.task_store.get_task(key) == closed
        assert env.execution_store.get_run_bundle(result_reference.scope) == closed_bundle

        altered = {**review_body, "result_artifact_id": "artifact.changed"}
        refused = client.post(review_path, json=altered)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "review_conflict"
        assert env.task_store.get_task(key) == closed
        assert env.execution_store.get_run_bundle(result_reference.scope) == closed_bundle
