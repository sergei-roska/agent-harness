from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from test_product_runtime_resource_factory import (
    PROJECTS,
    RUNTIME,
    _configure_codex_capsule,
    _runtime_command,
    _startup_root,
    _valid_root,
)

from agent_harness.contracts import GlobalInstructionBundle, RunScope
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import (
    PinnedProductTaskSnapshotSelector,
    ProductTaskSnapshotBinding,
    open_existing_product_task_submission_service,
)
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_runner_types import AdapterContext, QuotaReading
from agent_harness.core.product_snapshot import build_product_snapshot
from agent_harness.providers import FakeProviderAdapter
from agent_harness.runtime.local import LocalOwnerLock
from agent_harness.runtime.product_process_controller import ProductRuntimeProcessController
from agent_harness.runtime.product_resources import (
    ProductRuntimeResourceFactory,
    ProductRuntimeResources,
)
from agent_harness.state.sqlite_configuration import SQLiteConfigurationStore
from agent_harness.state.tasks import TaskKey


def test_product_api_composes_codex_only_catalog_before_first_owner(tmp_path: Path) -> None:
    root = _valid_root(tmp_path, invocation_version=4)
    owner_lock = LocalOwnerLock(root).acquire()
    owner_lock.close()
    provider_digest, _profiles_root = _configure_codex_capsule(root, selected=False)
    configuration = SQLiteConfigurationStore(root / "configuration.sqlite")
    project_id = PROJECTS[0]
    previous = configuration.get_latest_project(project_id)
    assert previous is not None
    configuration.save_project_revision(
        previous.model_copy(
            update={
                "config_revision": previous.config_revision + 1,
                "enabled_agent_ids": ("agent.codex",),
            }
        ),
        previous.config_revision,
    )

    service = open_existing_product_task_submission_service(
        root,
        RUNTIME,
        snapshot_selector=PinnedProductTaskSnapshotSelector(
            (ProductTaskSnapshotBinding(project_id, 2, "snapshot.codex-only"),)
        ),
    )

    resources = cast(ProductRuntimeResources, service._resources)
    assert resources.provider_runtime_observation.digest == provider_digest
    runner = cast(ProductRunner, resources.bindings[0].runner)
    catalog = resources.catalog
    agent = catalog.get_agent("agent.codex")
    profile = catalog.get_profile("profile.codex")
    assert agent is not None and profile is not None
    adapter = runner._adapter_factory(
        AdapterContext(
            task_key=TaskKey(project_id=project_id, task_id="task.codex-only"),
            agent=agent.agent,
            profile=profile.profile,
            workspace_resolver=lambda _reference: root,
        )
    )
    assert isinstance(adapter, FakeProviderAdapter)


def test_product_submission_survives_response_loss_and_reconciles_through_fixed_fake_owner(
    tmp_path: Path,
    request: pytest.FixtureRequest,
) -> None:
    root, start_command = _startup_root(tmp_path, command_id="command.m2-t1a.start")
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()
    quota = asyncio.run(
        cast(
            Coroutine[Any, Any, QuotaReading],
            cast(ProductRunner, resources.bindings[0].runner)._observer("profile.fake"),
        )
    )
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
        "display_title": "Review the durable submission",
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
        assert start_result.inspection.head is not None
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
        assert task_detail["task"]["display_title"] == "Review the durable submission"
        assert task_detail["task"]["state"] in {"PENDING", "RUNNING", "WAITING_FOR_QUOTA"}
        assert task_detail["current_run"]["run_id"] == "run.1"

        page = client.get(f"/api/v1/product/projects/{project_id}/tasks?limit=10")
        assert page.status_code == 200
        assert [item["task_id"] for item in page.json()["tasks"]] == [task_id]
        assert page.json()["tasks"][0]["display_title"] == "Review the durable submission"
        assert "goal" not in page.json()["tasks"][0]
        assert task_detail["evidence"]["current_run_storage_revision"] is not None

        stored_task = resources.tasks.get_task(TaskKey(project_id=project_id, task_id=task_id))
        assert stored_task is not None
        assert stored_task.task.display_title == "Review the durable submission"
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
        assert bundle.bundle.task.display_title == "Review the durable submission"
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


def test_product_submission_executes_fixed_fake_owner_and_approves_exact_result(
    tmp_path: Path,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, start_command = _startup_root(tmp_path, command_id="command.m2-t1d.start")
    resources = ProductRuntimeResourceFactory(root, RUNTIME).open_existing()

    async def observe_default_quota() -> QuotaReading:
        return await cast(ProductRunner, resources.bindings[0].runner)._observer("profile.fake")

    default_quota = asyncio.run(observe_default_quota())
    assert default_quota.observation.availability == "UNKNOWN"
    assert default_quota.observation.billing == "UNKNOWN"
    project_id = PROJECTS[0]
    snapshot_id = "snapshot.m2-t1d"
    build_product_snapshot(
        resources.catalog,
        resources.configuration,
        project_id=project_id,
        agent_ids=("agent.fake",),
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.m2-t1d",
            revision=1,
            text="Run the fixed fake provider only.",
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
        "client_request_id": "request.m2-t1d",
        "expected_project_revision": 1,
        "goal": "Complete one local fake Product Task.",
        "acceptance_criteria": ["The owner executes one test-only fake Attempt."],
        "constraints": ["Use agent.fake and the fixed fake provider only."],
    }
    controller = ProductRuntimeProcessController(root, RUNTIME)
    original_popen = subprocess.Popen
    start_attempted = False
    stopped = False
    owner_candidate: Any | None = None

    def stop_after_failure() -> None:
        nonlocal stopped
        if start_attempted and not stopped:
            if owner_candidate is not None and owner_candidate.process.poll() is not None:
                inspection = controller.inspect()
                assert inspection.lock_status == "AVAILABLE"
            else:
                cleanup = controller.stop(_runtime_command("command.m2-t1d.cleanup", "STOP", 1))
                assert cleanup.wait_status == "RESOLVED"
                assert cleanup.command is not None and cleanup.command.outcome == "SUCCEEDED"
                assert cleanup.child_exit_code == 0
                assert cleanup.inspection.lock_status == "AVAILABLE"
                stopped = True

    request.addfinalizer(stop_after_failure)

    owner_bootstrap = r"""import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from agent_harness.contracts.providers import ProviderObservationEvidence, QuotaObservation
from agent_harness.core.product_runner_types import QuotaReading
from agent_harness.runtime import product_generation
from agent_harness.runtime.product_owner import ProductRuntimeOwnerLoop
terminal_path = Path(sys.argv[-2])
turn_error_path = Path(sys.argv[-1])
original_loop = ProductRuntimeOwnerLoop.run_until_stopped
original_uncertain = ProductRuntimeOwnerLoop._uncertain
original_turn = ProductRuntimeOwnerLoop._run_owner_turn
async def traced_loop(self):
    try:
        result = await original_loop(self)
    except BaseException as error:
        terminal_path.write_text(
            f"RAISED:{type(error).__name__}:{error!r}", encoding="ascii"
        )
        raise
    terminal_path.write_text(
        f"{result.status}:{result.stop_command_id}:{result.reason}", encoding="ascii"
    )
    return result
async def traced_uncertain(self, reason):
    terminal_path.write_text(f"UNCERTAIN:{reason}", encoding="ascii")
    return await original_uncertain(self, reason)
async def traced_turn(self):
    try:
        outcome = await original_turn(self)
    except BaseException:
        turn_error_path.write_text(traceback.format_exc(), encoding="ascii")
        raise
    if getattr(outcome, "status", None) in ("FENCED", "STOPPED"):
        turn_error_path.write_text(f"TERMINAL_TURN:{outcome!r}", encoding="ascii")
    return outcome
ProductRuntimeOwnerLoop.run_until_stopped = traced_loop
ProductRuntimeOwnerLoop._uncertain = traced_uncertain
ProductRuntimeOwnerLoop._run_owner_turn = traced_turn
async def available_test_quota(profile_id):
    if profile_id != "profile.fake":
        raise RuntimeError("unexpected profile in test-only quota fixture")
    now = datetime.now(UTC)
    quota_evidence = ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="fixed-fake owner test: available quota",
        observed_at=now,
        test_only=True,
    )
    billing_evidence = ProviderObservationEvidence(
        source="TEST_FIXTURE",
        reference="fixed-fake owner test: subscription-included billing",
        observed_at=now,
        test_only=True,
    )
    return QuotaReading(
        observation=QuotaObservation(
            availability="AVAILABLE",
            billing="SUBSCRIPTION_INCLUDED",
            observed_at=now,
            quota_evidence=quota_evidence,
            billing_evidence=billing_evidence,
        ),
        max_used_percent=0,
    )
product_generation._fake_quota_observer = available_test_quota
sys.argv = ["product_owner_process", *sys.argv[1:-2]]
from agent_harness.runtime.product_owner_process import main
raise SystemExit(main())
"""

    def fixed_fake_owner_popen(
        args: Any,
        *pargs: Any,
        **kwargs: Any,
    ) -> subprocess.Popen[Any]:
        if (
            isinstance(args, (list, tuple))
            and len(args) > 3
            and list(args[1:4]) == ["-I", "-m", "agent_harness.runtime.product_owner_process"]
        ):
            args = [
                sys.executable,
                "-I",
                "-c",
                owner_bootstrap,
                *args[4:],
                str(tmp_path / "test-owner-loop-terminal.txt"),
                str(tmp_path / "test-owner-loop-turn-error.txt"),
            ]
        return original_popen(args, *pargs, **kwargs)

    with TestClient(
        app,
        base_url="http://127.0.0.1:8766",
        headers={"X-Agent-Harness": "1"},
        raise_server_exceptions=True,
    ) as client:
        task_path = f"/api/v1/product/projects/{project_id}/tasks"
        first = client.post(task_path, json=request_body)
        assert first.status_code == 202
        queued = first.json()["task"]
        assert queued["delivery_state"] == "QUEUED"
        assert queued["snapshot_id"] == snapshot_id
        task_id = queued["task_id"]
        task_key = TaskKey(project_id=project_id, task_id=task_id)
        assert resources.tasks.get_task(task_key) is None

        retried = client.post(task_path, json=request_body)
        assert retried.status_code == 202
        assert retried.json()["task"] == queued
        assert len(resources.submissions.list_queued(project_id, page_size=10).items) == 1

        with monkeypatch.context() as child_bootstrap_patch:
            child_bootstrap_patch.setattr(subprocess, "Popen", fixed_fake_owner_popen)
            start_attempted = True
            started = controller.start(start_command)
        assert started.wait_status == "RESOLVED", (
            started.wait_status,
            started.command,
            started.child_exit_code,
            started.inspection.head,
        )
        assert started.command is not None and started.command.outcome == "SUCCEEDED"
        start_head = started.inspection.head
        assert start_head is not None
        owner = start_head.owner
        assert owner is not None and owner.execution_basis == "FIXED_FAKE_V1"
        owner_candidate = next(
            (
                candidate
                for candidate in controller._candidates
                if candidate.command_id == start_command.command_id
            ),
            None,
        )
        assert owner_candidate is not None

        deadline = time.monotonic() + 30
        detail: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            current = client.post(task_path, json=request_body)
            assert current.status_code == 202
            current_receipt = current.json()["task"]
            assert current_receipt["task_id"] == task_id
            if current_receipt["delivery_state"] == "RECONCILED":
                response = client.get(f"{task_path}/{task_id}")
                if response.status_code == 200:
                    candidate = response.json()
                    if candidate["task"]["state"] == "WAITING_FOR_APPROVAL":
                        detail = candidate
                        break
            time.sleep(0.05)
        assert detail is not None
        assert detail["task"]["project_id"] == project_id
        assert detail["task"]["task_id"] == task_id
        assert detail["task"]["snapshot_id"] == snapshot_id
        assert detail["task"]["state"] == "WAITING_FOR_APPROVAL"
        assert detail["current_run"]["run_id"] == "run.1"

        task_page = client.get(f"{task_path}?limit=10")
        assert task_page.status_code == 200
        assert len(task_page.json()["tasks"]) == 1
        assert task_page.json()["tasks"][0]["task_id"] == task_id
        assert task_page.json()["tasks"][0]["current_run_id"] == "run.1"

        stored_task = resources.tasks.get_task(task_key)
        assert stored_task is not None
        assert stored_task.task.snapshot_id == snapshot_id
        scope = RunScope(project_id=project_id, task_id=task_id, run_id="run.1")
        stored_run = resources.execution.get_run_bundle(scope)
        assert stored_run is not None
        assert stored_run.bundle.task.snapshot_id == snapshot_id
        assert stored_run.bundle.run.snapshot_id == snapshot_id
        assert tuple(agent.agent_id for agent in stored_run.bundle.snapshot.agents) == (
            "agent.fake",
        )
        assert stored_run.bundle.task.project_id == project_id
        assert stored_run.bundle.task.task_id == task_id
        assert len(stored_run.bundle.attempts) == 1
        attempt = stored_run.bundle.attempts[0]
        assert attempt.agent_id == "agent.fake"
        assert attempt.provider_id == FakeProviderAdapter.identity.provider_id
        assert attempt.outcome == "SUCCEEDED"
        assert attempt.started_at is not None and attempt.finished_at is not None
        invocation = resources.invocations.get_invocation_for_attempt(scope, attempt.attempt_id)
        assert invocation is not None and invocation.receipt is not None
        assert invocation.plan.request.provider == FakeProviderAdapter.identity
        assert invocation.phase == "RECEIVED"
        result = invocation.receipt.response.exchange.result
        assert result is not None and result.outcome == "SUCCEEDED"

        review_target = detail["review_target"]
        assert review_target is not None
        assert review_target["run_id"] == scope.run_id
        result_artifact_id = review_target["artifact_id"]
        result_artifact_sha256 = review_target["sha256"]
        artifact_summary = next(
            item for item in detail["artifacts"] if item["artifact_id"] == result_artifact_id
        )
        assert artifact_summary["run_id"] == scope.run_id
        assert artifact_summary["sha256"] == result_artifact_sha256
        report_path = (
            f"{task_path}/{task_id}/review-report?run_id={scope.run_id}"
            f"&artifact_id={result_artifact_id}&sha256={result_artifact_sha256}"
        )
        report_response = client.get(report_path)
        assert report_response.status_code == 200
        report_body = report_response.json()
        assert report_body["target"]["run_id"] == scope.run_id
        assert report_body["target"]["artifact_id"] == result_artifact_id
        assert report_body["target"]["sha256"] == result_artifact_sha256
        assert report_body["report"]["project_id"] == project_id
        assert report_body["report"]["task_id"] == task_id
        workspace_head = resources.workspace_managers[0].inspect(task_id).head_commit
        head_commit_id = report_body["report"]["head_commit_id"]
        assert head_commit_id == workspace_head

        review_path = f"{task_path}/{task_id}/review"
        review_body = {
            "decision": "APPROVED",
            "result_artifact_id": result_artifact_id,
            "result_artifact_sha256": result_artifact_sha256,
        }
        approved = client.post(review_path, json=review_body)
        assert approved.status_code == 200
        approved_body = approved.json()
        assert approved_body["review"]["decision"] == "APPROVED"
        assert approved_body["review"]["task_state"] == "COMPLETED"
        assert approved_body["review"]["run_id"] == scope.run_id
        assert approved_body["review"]["result_artifact_id"] == result_artifact_id
        assert approved_body["review"]["result_artifact_sha256"] == result_artifact_sha256
        assert approved_body["review"]["head_commit_id"] == head_commit_id

        closed = resources.tasks.get_task(task_key)
        closed_run = resources.execution.get_run_bundle(scope)
        assert closed is not None and closed.review is not None and closed.closure is not None
        assert closed.task.state == "COMPLETED"
        assert closed.review.decision == "APPROVED"
        assert closed.review.result_artifact.artifact_id == result_artifact_id
        assert closed.review.result_artifact_sha256 == result_artifact_sha256
        assert closed.review.head_commit_id == head_commit_id
        assert closed.closure.run_state == "COMPLETED"
        assert closed_run is not None and closed_run.bundle.run.state == "COMPLETED"
        assert closed.closure.run_storage_revision == closed_run.storage_revision

        exact_retry = client.post(review_path, json=review_body)
        assert exact_retry.status_code == 200
        assert exact_retry.json() == approved_body
        assert resources.tasks.get_task(task_key) == closed
        assert resources.execution.get_run_bundle(scope) == closed_run

        altered = {**review_body, "result_artifact_id": "artifact.changed"}
        refused = client.post(review_path, json=altered)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "review_conflict"
        assert resources.tasks.get_task(task_key) == closed
        assert resources.execution.get_run_bundle(scope) == closed_run

        terminal_path = tmp_path / "test-owner-loop-terminal.txt"
        turn_error_path = tmp_path / "test-owner-loop-turn-error.txt"
        before_stop = controller.inspect()
        before_stop_owner = before_stop.head.owner if before_stop.head is not None else None
        candidate_exit_code = owner_candidate.process.poll()
        terminal_before_stop = (
            terminal_path.read_text(encoding="ascii") if terminal_path.exists() else None
        )
        assert (
            before_stop.status == "KNOWN"
            and before_stop_owner is not None
            and before_stop_owner.state == "RUNNING"
            and before_stop.process is not None
            and before_stop.process.status == "MATCH"
            and candidate_exit_code is None
            and terminal_before_stop is None
        ), (
            before_stop.head,
            before_stop.process,
            candidate_exit_code,
            terminal_before_stop,
            turn_error_path.read_text(encoding="ascii") if turn_error_path.exists() else None,
        )
        stop_command = _runtime_command("command.m2-t1d.stop", "STOP", 1)
        stop_result = controller.stop(stop_command)
        assert stop_result.wait_status == "RESOLVED", (
            "STOP did not resolve",
            before_stop.head,
            before_stop.process,
            candidate_exit_code,
            terminal_before_stop,
            turn_error_path.read_text(encoding="ascii") if turn_error_path.exists() else None,
            stop_result.command,
            stop_result.child_exit_code,
            stop_result.inspection.lock_status,
        )
        assert stop_result.command is not None and stop_result.command.outcome == "SUCCEEDED"
        assert stop_result.command.runtime_state == "STOPPED"
        assert stop_result.child_exit_code == 0
        assert stop_result.inspection.lock_status == "AVAILABLE"
        assert terminal_path.read_text(encoding="ascii") == (
            f"STOPPED:{stop_command.command_id}:None"
        )
        stopped = True

    assert stopped
    acquired = LocalOwnerLock(root).acquire()
    acquired.close()
