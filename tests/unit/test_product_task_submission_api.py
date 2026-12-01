from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ArtifactRecord,
    ArtifactReference,
    AttemptRecord,
    ConfigurationSnapshot,
    ExecutionBundle,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
    RunRecord,
    RunScope,
    StepRecord,
    TaskRecord,
    TaskState,
)
from agent_harness.contracts.evaluation import ProductChangeReport, encode_change_report
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.contracts.product_task_resume import ProductTaskResumeRequest
from agent_harness.contracts.runtime import (
    LocalProcessIdentity,
    RuntimeCommand,
    RuntimeCommandRecord,
    RuntimeOwnerIdentity,
    RuntimeOwnerRecord,
    RuntimeState,
)
from agent_harness.control_plane import product_api
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import ProductTaskSubmissionService
from agent_harness.core.product_runner import ProductRunner
from agent_harness.core.product_snapshot import PRODUCT_WORKSPACE_REF
from agent_harness.core.workspaces import (
    ProjectRepositorySettings,
    WorkspaceManager,
    WorkspaceSettings,
)
from agent_harness.state.artifacts import artifact_locator
from agent_harness.state.execution import StoredExecutionBundle
from agent_harness.state.interfaces import StorageUnavailable
from agent_harness.state.product_catalog import (
    ProvenanceAgent,
    ProvenanceRole,
    RoleApproval,
    SnapshotProvenance,
    snapshot_sha256,
)
from agent_harness.state.product_submissions import (
    ProductSubmissionConflict,
    ProductSubmissionReceipt,
    StoredProductSubmission,
)
from agent_harness.state.runtime_control import RuntimeControlHead
from agent_harness.state.sqlite_product_task_cancellations import (
    SQLiteProductTaskCancellationStore,
)
from agent_harness.state.sqlite_product_task_resumes import SQLiteProductTaskResumeStore
from agent_harness.state.tasks import (
    ProductClosureEvidence,
    StoredTaskRecord,
    TaskClosureEvidence,
    TaskPage,
    TaskPageCursor,
    TaskReviewDecision,
)

PORT = 8766
PROJECT_ID = "project.product-api"
ROLE_ID = "role.developer"
AGENT_ID = "agent.developer"
SNAPSHOT_ID = "snapshot.product-api"
NOW = datetime(2026, 11, 9, 12, tzinfo=UTC)


def project(
    revision: int = 1,
    *,
    project_id: str = PROJECT_ID,
    name: str = "Product API project",
) -> ProjectDefinition:
    return ProjectDefinition(
        project_id=project_id,
        config_revision=revision,
        name=name,
        workspace_ref=PRODUCT_WORKSPACE_REF,
        project_type="software",
        enabled_role_ids=(ROLE_ID,),
        enabled_agent_ids=(AGENT_ID,),
    )


def snapshot(project_value: ProjectDefinition | None = None) -> ConfigurationSnapshot:
    selected_project = project_value or project()
    role = RoleDefinition(role_id=ROLE_ID, revision=1, name="Developer")
    agent = AgentDefinition(
        agent_id=AGENT_ID,
        revision=1,
        name="Developer agent",
        role_id=ROLE_ID,
        role_revision=1,
        provider_id="provider.fake",
        profile_id="profile.fake",
    )
    profile = AccountProfile(
        profile_id="profile.fake",
        revision=1,
        name="Offline profile",
        provider_id="provider.fake",
    )
    return ConfigurationSnapshot(
        snapshot_id=SNAPSHOT_ID,
        created_at=NOW,
        global_instructions=GlobalInstructionBundle(
            bundle_id="global.product-api", revision=1, text="Product API fixture instructions"
        ),
        project=selected_project,
        roles=(role,),
        agents=(agent,),
        profiles=(profile,),
    )


class FakeConfiguration:
    def __init__(
        self, selected_project: ProjectDefinition, selected_snapshot: ConfigurationSnapshot
    ):
        self.latest_project = selected_project
        self.selected_snapshot = selected_snapshot
        self.project_reads: list[tuple[str, int]] = []
        self.snapshot_reads: list[tuple[str, str]] = []
        self.additional_projects: dict[str, ProjectDefinition] = {}
        self.revision_overrides: dict[tuple[str, int], ProjectDefinition | None] = {}
        self.error: Exception | None = None

    def get_latest_project(self, project_id: str) -> ProjectDefinition | None:
        if self.error is not None:
            raise self.error
        if project_id == self.latest_project.project_id:
            return self.latest_project
        return self.additional_projects.get(project_id)

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None:
        self.project_reads.append((project_id, revision))
        if self.error is not None:
            raise self.error
        if (project_id, revision) in self.revision_overrides:
            return self.revision_overrides[(project_id, revision)]
        selected = self.get_latest_project(project_id)
        if selected is not None and revision == selected.config_revision:
            return selected
        return None

    def get_snapshot(self, project_id: str, snapshot_id: str) -> ConfigurationSnapshot | None:
        self.snapshot_reads.append((project_id, snapshot_id))
        if project_id == PROJECT_ID and snapshot_id == SNAPSHOT_ID:
            return self.selected_snapshot
        return None


class FakeCatalog:
    def __init__(self, selected_snapshot: ConfigurationSnapshot):
        approval = RoleApproval(
            role_id=ROLE_ID,
            role_revision=1,
            sequence=1,
            actor="operator.local",
            approved_at=NOW,
        )
        self.provenance = SnapshotProvenance(
            project_id=PROJECT_ID,
            snapshot_id=SNAPSHOT_ID,
            snapshot_sha256=snapshot_sha256(selected_snapshot),
            recorded_at=NOW,
            roles=(
                ProvenanceRole(
                    role_id=ROLE_ID,
                    role_revision=1,
                    status="PRODUCT",
                    approval=approval,
                ),
            ),
            agents=(
                ProvenanceAgent(
                    agent_id=AGENT_ID,
                    agent_revision=1,
                    role_id=ROLE_ID,
                    role_revision=1,
                    profile_id="profile.fake",
                    status="PRODUCT",
                ),
            ),
        )

    def get_provenance(self, project_id: str, snapshot_id: str) -> SnapshotProvenance | None:
        if (project_id, snapshot_id) == (PROJECT_ID, SNAPSHOT_ID):
            return self.provenance
        return None

    def verify_provenance(self, provenance: SnapshotProvenance) -> None:
        if provenance != self.provenance:
            raise ValueError("provenance mismatch")


class FakeSubmissions:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str], StoredProductSubmission] = {}
        self.register_calls = 0

    def get_by_request(
        self, project_id: str, client_request_id: str
    ) -> StoredProductSubmission | None:
        return self.records.get((project_id, client_request_id))

    def register(self, request_json: bytes, snapshot_id: str) -> StoredProductSubmission:
        self.register_calls += 1
        request = ProductTaskSubmissionRequest.model_validate_json(request_json)
        key = (request.project_id, request.client_request_id)
        existing = self.records.get(key)
        if existing is not None:
            if existing.request.canonical_request_json != request.canonical_request_json:
                raise ProductSubmissionConflict("request identity conflict")
            return existing
        stored = StoredProductSubmission(
            request=request,
            receipt=ProductSubmissionReceipt(
                project_id=request.project_id,
                client_request_id=request.client_request_id,
                task_id="task.product-api.one",
                snapshot_id=snapshot_id,
                sequence=1,
                request_sha256=request.request_sha256,
                recorded_at=NOW,
                delivery_state="QUEUED",
            ),
        )
        self.records[key] = stored
        return stored


class FakeTasks:
    def __init__(self) -> None:
        self.pages: dict[str | None, TaskPage] = {}
        self.calls: list[tuple[str, TaskPageCursor | None, int]] = []
        self.records: dict[tuple[str, str], StoredTaskRecord] = {}
        self.get_calls: list[tuple[str, str]] = []
        self.error: Exception | None = None

    def get_task(self, key: Any) -> StoredTaskRecord | None:
        self.get_calls.append((key.project_id, key.task_id))
        if self.error is not None:
            raise self.error
        return self.records.get((key.project_id, key.task_id))

    def list_project_tasks(
        self,
        project_id: str,
        *,
        after: TaskPageCursor | None,
        page_size: int,
    ) -> TaskPage:
        self.calls.append((project_id, after, page_size))
        if self.error is not None:
            raise self.error
        key = None if after is None else after.task_id
        return self.pages[key]


class FakeReviewRunner:
    def __init__(self, resources: Any) -> None:
        self.resources = resources
        self.calls: list[tuple[Any, str, str, str, str]] = []
        self.error: Exception | None = None
        self.closure_revision_delta = 0

    async def record_review(
        self,
        key: Any,
        *,
        decision: Literal["APPROVED", "REJECTED"],
        actor_id: str,
        expected_result_artifact_id: str,
        expected_result_artifact_sha256: str,
    ) -> Any:
        self.calls.append(
            (
                key,
                decision,
                actor_id,
                expected_result_artifact_id,
                expected_result_artifact_sha256,
            )
        )
        if self.error is not None:
            raise self.error
        stored = self.resources.tasks.records[(key.project_id, key.task_id)]
        if stored.review is not None:
            if (
                stored.review.decision != decision
                or stored.review.result_artifact.artifact_id != expected_result_artifact_id
                or stored.review.result_artifact_sha256 != expected_result_artifact_sha256
            ):
                from agent_harness.core.product_runner_types import RunnerConflict

                raise RunnerConflict("the exact review request changed")
            return SimpleNamespace(status="CLOSED", task_state=stored.task.state)

        if stored.task.state != "WAITING_FOR_APPROVAL" or not stored.task.result_artifact_refs:
            from agent_harness.core.product_runner_types import RunnerRefused

            raise RunnerRefused("Task is not reviewable")
        result_reference = stored.task.result_artifact_refs[-1]
        run_bundle = self.resources.execution.get_run_bundle(stored.current_run)
        result_record = next(
            item
            for item in run_bundle.bundle.artifacts
            if item.artifact_id == result_reference.artifact_id
            and item.scope == result_reference.scope
        )
        if (
            result_reference.artifact_id != expected_result_artifact_id
            or result_record.content_sha256 != expected_result_artifact_sha256
        ):
            from agent_harness.core.product_runner_types import RunnerConflict

            raise RunnerConflict("the result changed")

        review = TaskReviewDecision(
            decision=decision,
            actor_id=actor_id,
            decided_at=NOW,
            result_artifact=result_reference,
            result_artifact_sha256=result_record.content_sha256,
            head_commit_id="a" * 40,
        )
        final_state: Literal["COMPLETED", "FAILED"] = (
            "COMPLETED" if decision == "APPROVED" else "FAILED"
        )
        report_record = ArtifactRecord(
            artifact_id="artifact.review",
            scope=stored.current_run,
            locator="content:review-report",
            content_sha256="c" * 64,
            byte_count=1,
            media_type="application/json",
            created_at=NOW,
        )
        self.resources.execution.artifacts[
            (
                report_record.scope.project_id,
                report_record.scope.task_id,
                report_record.scope.run_id,
                report_record.artifact_id,
            )
        ] = report_record
        report_reference = ArtifactReference(
            artifact_id=report_record.artifact_id,
            scope=report_record.scope,
        )
        task = stored.task.model_copy(
            update={
                "state": final_state,
                "updated_at": NOW,
                "finished_at": NOW,
                "validation_artifact_refs": (report_reference,),
            }
        )
        updated_bundle = run_bundle.bundle.model_copy(
            update={
                "task": task,
                "run": run_bundle.bundle.run.model_copy(
                    update={"state": "COMPLETED", "updated_at": NOW, "finished_at": NOW}
                ),
                "artifacts": (*run_bundle.bundle.artifacts, report_record),
            }
        )
        self.resources.tasks.records[(key.project_id, key.task_id)] = StoredTaskRecord(
            storage_revision=stored.storage_revision + 1,
            task=task,
            current_run=stored.current_run,
            closure=TaskClosureEvidence(
                run_storage_revision=(
                    run_bundle.storage_revision + 1 + self.closure_revision_delta
                ),
                run_state="COMPLETED",
                product=ProductClosureEvidence(attempts=()),
            ),
            review=review,
        )
        self.resources.execution.runs[stored.current_run] = StoredExecutionBundle(
            storage_revision=run_bundle.storage_revision + 1,
            bundle=updated_bundle,
        )
        return SimpleNamespace(status="CLOSED", task_state=final_state)


class FakeResources:
    def __init__(
        self, selected_project: ProjectDefinition, selected_snapshot: ConfigurationSnapshot
    ):
        self.configuration = FakeConfiguration(selected_project, selected_snapshot)
        self.catalog = FakeCatalog(selected_snapshot)
        self.submissions = FakeSubmissions()
        self.task_resumes: Any = FakeTaskResumes()
        self.task_cancellations: Any = FakeTaskCancellations()
        self.tasks = FakeTasks()
        self.execution = FakeExecution()
        self.artifacts = FakeArtifactContentStore()
        self.review_runner = FakeReviewRunner(self)
        self.bindings: tuple[FakeBinding, ...] = (
            FakeBinding(project_id=PROJECT_ID, role_id=ROLE_ID, runner=self.review_runner),
        )
        self.validate_calls = 0
        self.validate_errors: dict[int, Exception] = {}

    def validate(self) -> None:
        self.validate_calls += 1
        error = self.validate_errors.get(self.validate_calls)
        if error is not None:
            raise error


class FakeTaskResumes:
    def __init__(self) -> None:
        self.register_calls: list[bytes] = []
        self.error: Exception | None = None

    def register(self, request_json: bytes) -> Any:
        self.register_calls.append(request_json)
        if self.error is not None:
            raise self.error
        raise AssertionError("resume test must install an explicit store")


class FakeTaskCancellations:
    def __init__(self) -> None:
        self.register_calls: list[bytes] = []
        self.error: Exception | None = None

    def register(self, request_json: bytes) -> Any:
        self.register_calls.append(request_json)
        if self.error is not None:
            raise self.error
        raise AssertionError("cancellation test must install an explicit store")


@dataclass(frozen=True)
class FakeBinding:
    project_id: str
    role_id: str
    runner: Any = None


class FakeExecution:
    def __init__(self) -> None:
        self.runs: dict[RunScope, StoredExecutionBundle] = {}
        self.artifacts: dict[tuple[str, str, str, str], ArtifactRecord] = {}
        self.run_calls: list[RunScope] = []
        self.artifact_calls: list[Any] = []
        self.run_error: Exception | None = None
        self.artifact_error: Exception | None = None

    def get_run_bundle(self, scope: RunScope) -> StoredExecutionBundle | None:
        self.run_calls.append(scope)
        if self.run_error is not None:
            raise self.run_error
        return self.runs.get(scope)

    def get_artifact(self, reference: Any) -> ArtifactRecord | None:
        self.artifact_calls.append(reference)
        if self.artifact_error is not None:
            raise self.artifact_error
        return self.artifacts.get(
            (
                reference.scope.project_id,
                reference.scope.task_id,
                reference.scope.run_id,
                reference.artifact_id,
            )
        )


class FakeArtifactContentStore:
    def __init__(self) -> None:
        self.contents: dict[tuple[str, str, str, str], bytes] = {}
        self.read_calls: list[ArtifactRecord] = []
        self.error: Exception | None = None

    def read_artifact(self, record: ArtifactRecord) -> bytes | None:
        self.read_calls.append(record)
        if self.error is not None:
            raise self.error
        return self.contents.get(
            (
                record.scope.project_id,
                record.scope.task_id,
                record.scope.run_id,
                record.artifact_id,
            )
        )


class FixedSnapshotSelector:
    def __init__(self, snapshot_id: str = SNAPSHOT_ID):
        self.snapshot_id = snapshot_id
        self.calls: list[tuple[str, int]] = []

    def select_snapshot(self, project_id: str, project_revision: int) -> str | None:
        self.calls.append((project_id, project_revision))
        return self.snapshot_id


@dataclass(frozen=True)
class LocalResponse:
    status_code: int
    headers: dict[str, str]
    content: bytes

    def json(self) -> dict[str, Any]:
        return cast(dict[str, Any], json.loads(self.content))


def make_app(service: ProductTaskSubmissionService) -> FastAPI:
    return create_app(None, port=PORT, product_task_submission_service=service)


def make_service(
    selected_project: ProjectDefinition | None = None,
    selected_snapshot: ConfigurationSnapshot | None = None,
    selector: FixedSnapshotSelector | None = None,
    *,
    runtime_head_reader: Any = None,
    expected_runtime_id: str | None = None,
    runtime_controller_factory: Any = None,
) -> tuple[ProductTaskSubmissionService, FakeResources, FixedSnapshotSelector]:
    selected_project = selected_project or project()
    selected_snapshot = selected_snapshot or snapshot(selected_project)
    resources = FakeResources(selected_project, selected_snapshot)
    selected_selector = selector or FixedSnapshotSelector()
    return (
        ProductTaskSubmissionService(
            cast(Any, resources),
            snapshot_selector=selected_selector,
            runtime_head_reader=runtime_head_reader,
            expected_runtime_id=expected_runtime_id,
            runtime_controller_factory=runtime_controller_factory,
        ),
        resources,
        selected_selector,
    )


class FakeRuntimeHeadReader:
    def __init__(self, head: object | None = None, error: Exception | None = None) -> None:
        self.head = head
        self.error = error
        self.calls = 0

    def get_head(self) -> object:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.head


def _runtime_control_head(
    owner_state: RuntimeState | None = None,
    *,
    runtime_id: str = "runtime.product-api",
    owner_runtime_id: str | None = None,
    owner_generation: int = 3,
    revision: int = 17,
    recovery_only: bool = False,
) -> RuntimeControlHead:
    owner = None
    if owner_state is not None:
        terminal = owner_state in ("STOPPED", "FAILED")
        owner = RuntimeOwnerRecord(
            identity=RuntimeOwnerIdentity(
                runtime_id=runtime_id if owner_runtime_id is None else owner_runtime_id,
                generation=owner_generation,
                owner_token="a" * 64,
            ),
            process=LocalProcessIdentity(
                boot_id="01234567-89ab-cdef-0123-456789abcdef",
                pid=123,
                start_time_ticks=456,
            ),
            state=owner_state,
            created_at=NOW - timedelta(minutes=2),
            updated_at=NOW - timedelta(minutes=1),
            finished_at=NOW - timedelta(minutes=1) if terminal else None,
            reason=(
                "private owner reason" if owner_state in ("RECOVERY_REQUIRED", "FAILED") else None
            ),
        )
    return RuntimeControlHead(
        runtime_id=runtime_id,
        revision=revision,
        last_generation=owner_generation if owner is not None else 0,
        owner=owner,
        recovery_only=recovery_only,
    )


def request(
    app: FastAPI,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    extra_headers: dict[bytes, bytes] | None = None,
    host: str | None = None,
) -> LocalResponse:
    request_path, _, query = path.partition("?")
    raw_body = b"" if body is None else json.dumps(body).encode("utf-8")
    messages: list[dict[str, Any]] = [
        {"type": "http.request", "body": raw_body, "more_body": False}
    ]
    sent: list[dict[str, Any]] = []
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": request_path,
        "raw_path": request_path.encode("ascii"),
        "query_string": query.encode("ascii"),
        "root_path": "",
        "headers": [
            (b"host", (host or f"127.0.0.1:{PORT}").encode("ascii")),
            (b"content-type", b"application/json"),
            (b"x-agent-harness", b"1"),
        ]
        + ([] if extra_headers is None else list(extra_headers.items())),
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", PORT),
    }

    async def receive() -> MutableMapping[str, Any]:
        if messages:
            return messages.pop(0)
        return {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(dict(message))

    asyncio.run(app(cast(Any, scope), receive, send))
    start = next(message for message in sent if message["type"] == "http.response.start")
    response_body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    return LocalResponse(
        status_code=start["status"],
        headers={
            name.decode("latin-1").lower(): value.decode("latin-1")
            for name, value in start["headers"]
        },
        content=response_body,
    )


def submit(app: FastAPI, **overrides: Any) -> LocalResponse:
    body = {
        "expected_project_revision": 1,
        "goal": "Implement the requested Product change",
        "acceptance_criteria": ["The durable request is retained."],
        "constraints": ["Keep delivery under the Runtime owner."],
        "client_request_id": "request.product-api.one",
    }
    body.update(overrides)
    return request(app, "POST", f"/api/v1/product/projects/{PROJECT_ID}/tasks", body)


def resume(app: FastAPI, task_id: str, client_request_id: str) -> LocalResponse:
    return request(
        app,
        "POST",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{task_id}/resume",
        {"client_request_id": client_request_id},
    )


def cancel(
    app: FastAPI, task_id: str, client_request_id: str, *, project_id: str = PROJECT_ID
) -> LocalResponse:
    return request(
        app,
        "POST",
        f"/api/v1/product/projects/{project_id}/tasks/{task_id}/cancel",
        {"client_request_id": client_request_id},
    )


def review(
    app: FastAPI,
    task_id: str,
    decision: Literal["APPROVED", "REJECTED"] = "APPROVED",
    *,
    result_artifact_id: str = "artifact.result",
    result_artifact_sha256: str = "b" * 64,
    extra: dict[str, Any] | None = None,
) -> LocalResponse:
    body: dict[str, Any] = {
        "decision": decision,
        "result_artifact_id": result_artifact_id,
        "result_artifact_sha256": result_artifact_sha256,
    }
    if extra is not None:
        body.update(extra)
    return request(
        app,
        "POST",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{task_id}/review",
        body,
    )


@pytest.fixture(autouse=True)
def use_direct_async_service_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    async def invoke_directly(function: Any, *args: Any, **kwargs: Any) -> Any:
        return function(*args, **kwargs)

    monkeypatch.setattr(product_api, "run_in_threadpool", invoke_directly)


def test_product_submit_persists_queue_receipt_without_synthesizing_task_state() -> None:
    service, resources, selector = make_service()
    app = make_app(service)
    response = submit(app)

    assert response.status_code == 202
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["task"]["task_id"] == "task.product-api.one"
    assert body["task"]["delivery_state"] == "QUEUED"
    assert body["task"]["task_state"] is None
    assert resources.submissions.register_calls == 1
    assert resources.validate_calls == 1
    assert selector.calls == [(PROJECT_ID, 1)]


def test_product_project_list_returns_only_bound_identity_metadata() -> None:
    service, resources, _ = make_service()
    response = request(make_app(service), "GET", "/api/v1/product/projects")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "projects": [
            {
                "project_id": PROJECT_ID,
                "name": "Product API project",
                "config_revision": 1,
            }
        ]
    }
    assert resources.validate_calls == 2
    assert resources.configuration.project_reads == [(PROJECT_ID, 1)]
    assert resources.configuration.snapshot_reads == []
    assert resources.submissions.register_calls == 0
    assert resources.tasks.calls == []
    assert resources.execution.run_calls == []


def test_product_project_list_is_sorted_and_reads_multiple_bound_projects() -> None:
    service, resources, _ = make_service()
    second_id = "project.product-api.second"
    second = project(project_id=second_id, name="Second project")
    resources.configuration.additional_projects[second_id] = second
    resources.bindings = (
        FakeBinding(project_id=second_id, role_id=ROLE_ID),
        FakeBinding(project_id=PROJECT_ID, role_id=ROLE_ID),
    )

    response = request(make_app(service), "GET", "/api/v1/product/projects")

    assert response.status_code == 200
    assert response.json() == {
        "projects": [
            {"project_id": PROJECT_ID, "name": "Product API project", "config_revision": 1},
            {"project_id": second_id, "name": "Second project", "config_revision": 1},
        ]
    }
    assert resources.configuration.project_reads == [(second_id, 1), (PROJECT_ID, 1)]
    assert resources.configuration.snapshot_reads == []


def test_product_project_list_requires_unique_bindings_and_enabled_role() -> None:
    service, resources, _ = make_service()
    resources.bindings = (
        FakeBinding(project_id=PROJECT_ID, role_id=ROLE_ID),
        FakeBinding(project_id=PROJECT_ID, role_id=ROLE_ID),
    )
    response = request(make_app(service), "GET", "/api/v1/product/projects")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_projects_unavailable"

    service, resources, _ = make_service()
    resources.bindings = (FakeBinding(project_id=PROJECT_ID, role_id="role.unbound"),)
    response = request(make_app(service), "GET", "/api/v1/product/projects")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_projects_unavailable"


def test_product_project_list_fails_closed_for_missing_or_mismatched_configuration() -> None:
    service, resources, _ = make_service()
    resources.bindings = (FakeBinding(project_id="project.missing", role_id=ROLE_ID),)
    response = request(make_app(service), "GET", "/api/v1/product/projects")
    assert response.status_code == 503

    service, resources, _ = make_service()
    resources.configuration.revision_overrides[(PROJECT_ID, 1)] = project(
        name="Mismatched revision"
    )
    response = request(make_app(service), "GET", "/api/v1/product/projects")
    assert response.status_code == 503
    assert "Mismatched revision" not in response.content.decode("utf-8")


@pytest.mark.parametrize("failed_validation_call", [1, 2])
def test_product_project_list_fails_closed_on_resource_validation_error(
    failed_validation_call: int,
) -> None:
    service, resources, _ = make_service()
    resources.validate_errors[failed_validation_call] = RuntimeError(
        "/private/state/product.sqlite"
    )

    response = request(make_app(service), "GET", "/api/v1/product/projects")

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "error": {
            "code": "product_projects_unavailable",
            "message": "the Product Projects are unavailable",
        }
    }
    assert "/private/state/product.sqlite" not in response.content.decode("utf-8")


def test_product_project_list_fails_closed_on_configuration_error() -> None:
    service, resources, _ = make_service()
    resources.configuration.error = RuntimeError("private configuration detail")

    response = request(make_app(service), "GET", "/api/v1/product/projects")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_projects_unavailable"
    assert "private configuration detail" not in response.content.decode("utf-8")


def test_product_project_list_requires_product_composition_and_loopback_host() -> None:
    unconfigured = create_app(None, port=PORT)
    response = request(unconfigured, "GET", "/api/v1/product/projects")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"

    service, _, _ = make_service()
    response = request(
        make_app(service), "GET", "/api/v1/product/projects", host="example.invalid:8766"
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden_host"


def test_product_runtime_status_reports_only_the_existing_journal_head() -> None:
    head = _runtime_control_head("RUNNING", recovery_only=True)
    reader = FakeRuntimeHeadReader(head)
    service, resources, _ = make_service(
        runtime_head_reader=reader,
        expected_runtime_id="runtime.product-api",
    )

    application = make_app(service)
    health = request(application, "GET", "/health")
    response = request(application, "GET", "/api/v1/product/runtime/status")

    assert health.json()["product_runtime"] == {
        "available": True,
        "status": "commands_configured",
    }
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {
        "runtime_id",
        "observed_at",
        "journal_revision",
        "last_generation",
        "recovery_only",
        "recorded_owner",
        "start_command",
        "stop_command",
    }
    assert body["runtime_id"] == "runtime.product-api"
    assert body["journal_revision"] == 17
    assert body["last_generation"] == 3
    assert body["recovery_only"] is True
    assert datetime.fromisoformat(body["observed_at"].replace("Z", "+00:00")).tzinfo is not None
    assert body["recorded_owner"] == {
        "state": "RUNNING",
        "generation": 3,
        "execution_basis": None,
        "created_at": (NOW - timedelta(minutes=2)).isoformat().replace("+00:00", "Z"),
        "updated_at": (NOW - timedelta(minutes=1)).isoformat().replace("+00:00", "Z"),
        "finished_at": None,
    }
    serialized = response.content.decode("utf-8")
    for secret_or_process_fact in (
        "owner_token",
        "aaaaaaaaaaaaaaaa",
        "boot_id",
        "01234567-89ab-cdef-0123-456789abcdef",
        '"pid"',
        '"process"',
        '"lock"',
        '"reason"',
        "private owner reason",
    ):
        assert secret_or_process_fact not in serialized
    assert reader.calls == 1
    assert resources.validate_calls == 2


def test_product_runtime_status_keeps_no_owner_distinct_from_a_recorded_state() -> None:
    reader = FakeRuntimeHeadReader(
        RuntimeControlHead(
            runtime_id="runtime.product-api",
            revision=0,
            last_generation=0,
            recovery_only=False,
        )
    )
    service, resources, _ = make_service(
        runtime_head_reader=reader,
        expected_runtime_id="runtime.product-api",
    )

    response = request(make_app(service), "GET", "/api/v1/product/runtime/status")

    assert response.status_code == 200
    assert response.json()["recorded_owner"] is None
    assert response.json()["start_command"] is None
    assert response.json()["stop_command"] is None
    assert "state" not in response.json()
    assert response.json()["last_generation"] == 0
    assert resources.validate_calls == 2


@pytest.mark.parametrize(
    ("execution_basis", "operation"),
    [("FIXED_FAKE_V1", "START"), ("CODEX_PROCESS_BOUND_V1", "START")],
)
def test_product_runtime_start_api_preserves_explicit_execution_basis_and_exact_command(
    execution_basis: Literal["FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"],
    operation: Literal["START"],
) -> None:
    command = RuntimeCommand(
        command_id="command.product-api-start",
        runtime_id="runtime.product-api",
        actor_ref="actor.local-ui",
        operation=operation,
        target_generation=4,
        requested_at=NOW,
        deadline=NOW + timedelta(seconds=30),
        execution_basis=execution_basis,
    )
    selected: list[str] = []
    delivered: list[RuntimeCommand] = []

    class FakeController:
        def start(self, request_command: RuntimeCommand) -> Any:
            delivered.append(request_command)
            record = RuntimeCommandRecord(command=request_command, outcome="PENDING")
            return SimpleNamespace(
                command=record,
                inspection=SimpleNamespace(status="KNOWN", lock_status="AVAILABLE"),
                wait_status="TIMED_OUT",
                spawned_candidate=False,
            )

        def stop(self, request_command: RuntimeCommand) -> Any:
            raise AssertionError("START route called STOP")

    def controller_factory(
        basis: Literal["FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"],
    ) -> FakeController:
        selected.append(basis)
        return FakeController()

    head = FakeRuntimeHeadReader(_runtime_control_head(None))
    service, _, _ = make_service(
        runtime_head_reader=head,
        expected_runtime_id="runtime.product-api",
        runtime_controller_factory=controller_factory,
    )

    response = request(
        make_app(service),
        "POST",
        "/api/v1/product/runtime/start",
        {"execution_basis": execution_basis, "command": command.model_dump(mode="json")},
    )

    assert response.status_code == 200
    assert selected == [execution_basis]
    assert delivered == [command]
    assert response.json() == {
        "command": {
            "command_id": command.command_id,
            "execution_basis": execution_basis,
            "operation": "START",
            "outcome": "PENDING",
            "target_generation": 4,
        },
        "execution_basis": execution_basis,
        "inspection_status": "KNOWN",
        "lock_status": "AVAILABLE",
        "spawned_candidate": False,
        "wait_status": "TIMED_OUT",
    }


def test_product_runtime_start_api_refuses_implicit_fake_or_live_substitution() -> None:
    command = RuntimeCommand(
        command_id="command.product-api-start-invalid",
        runtime_id="runtime.product-api",
        actor_ref="actor.local-ui",
        operation="START",
        target_generation=4,
        requested_at=NOW,
        deadline=NOW + timedelta(seconds=30),
        execution_basis="FIXED_FAKE_V1",
    )
    selected: list[str] = []

    def controller_factory(
        basis: Literal["FIXED_FAKE_V1", "CODEX_PROCESS_BOUND_V1"],
    ) -> Any:
        selected.append(basis)
        raise AssertionError("invalid execution-basis request constructed a controller")

    service, _, _ = make_service(
        runtime_head_reader=FakeRuntimeHeadReader(_runtime_control_head(None)),
        expected_runtime_id="runtime.product-api",
        runtime_controller_factory=controller_factory,
    )

    response = request(
        make_app(service),
        "POST",
        "/api/v1/product/runtime/start",
        {"execution_basis": "CODEX_PROCESS_BOUND_V1", "command": command.model_dump(mode="json")},
    )

    assert response.status_code == 422
    assert selected == []


@pytest.mark.parametrize(
    "owner_state",
    ["STARTING", "RUNNING", "STOPPING", "RECOVERY_REQUIRED", "STOPPED", "FAILED"],
)
def test_product_runtime_status_projects_each_recorded_owner_lifecycle_state(
    owner_state: RuntimeState,
) -> None:
    reader = FakeRuntimeHeadReader(_runtime_control_head(owner_state))
    service, _, _ = make_service(
        runtime_head_reader=reader,
        expected_runtime_id="runtime.product-api",
    )

    response = request(make_app(service), "GET", "/api/v1/product/runtime/status")

    assert response.status_code == 200
    assert response.json()["recorded_owner"]["state"] == owner_state
    assert response.json()["recorded_owner"]["generation"] == 3


@pytest.mark.parametrize("failure", ["reader", "before_validation", "after_validation"])
def test_product_runtime_status_fails_closed_without_leaking_reader_or_resource_errors(
    failure: str,
) -> None:
    reader = FakeRuntimeHeadReader(
        _runtime_control_head("RUNNING"),
        error=RuntimeError("/private/runtime-control.sqlite owner token secret"),
    )
    service, resources, _ = make_service(
        runtime_head_reader=reader,
        expected_runtime_id="runtime.product-api",
    )
    if failure == "before_validation":
        resources.validate_errors[1] = RuntimeError("private first validation detail")
    elif failure == "after_validation":
        reader.error = None
        resources.validate_errors[2] = RuntimeError("private final validation detail")

    response = request(make_app(service), "GET", "/api/v1/product/runtime/status")

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "error": {
            "code": "product_runtime_status_unavailable",
            "message": "the Product Runtime journal status is unavailable",
        }
    }
    assert "/private/runtime-control.sqlite" not in response.content.decode("utf-8")
    assert "secret" not in response.content.decode("utf-8")
    assert resources.validate_calls == (1 if failure == "before_validation" else 2)
    assert reader.calls == (0 if failure == "before_validation" else 1)


@pytest.mark.parametrize("bad_head", [object(), "invalid", None])
def test_product_runtime_status_rejects_wrong_missing_and_malformed_heads(
    bad_head: object,
) -> None:
    if bad_head == "invalid":
        bad_head = RuntimeControlHead.model_construct(
            runtime_id="runtime.product-api",
            revision=-1,
            last_generation=0,
            owner=None,
            recovery_only=False,
        )
    reader = FakeRuntimeHeadReader(bad_head)
    service, resources, _ = make_service(
        runtime_head_reader=reader,
        expected_runtime_id="runtime.product-api",
    )

    response = request(make_app(service), "GET", "/api/v1/product/runtime/status")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_runtime_status_unavailable"
    assert resources.validate_calls == 2


@pytest.mark.parametrize("wrong_runtime_id", ["runtime.foreign", "runtime.product-api"])
def test_product_runtime_status_rejects_wrong_runtime_and_nested_owner_binding(
    wrong_runtime_id: str,
) -> None:
    head = (
        RuntimeControlHead(
            runtime_id="runtime.foreign",
            revision=1,
            last_generation=0,
            recovery_only=False,
        )
        if wrong_runtime_id == "runtime.foreign"
        else _runtime_control_head("RUNNING", owner_runtime_id="runtime.foreign")
    )
    reader = FakeRuntimeHeadReader(head)
    service, resources, _ = make_service(
        runtime_head_reader=reader,
        expected_runtime_id="runtime.product-api",
    )

    response = request(make_app(service), "GET", "/api/v1/product/runtime/status")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_runtime_status_unavailable"
    assert resources.validate_calls == 2


def test_product_runtime_status_requires_composed_reader_and_protected_route() -> None:
    service, _, _ = make_service()
    response = request(make_app(service), "GET", "/api/v1/product/runtime/status")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_runtime_status_unavailable"

    service, _, _ = make_service(
        runtime_head_reader=FakeRuntimeHeadReader(_runtime_control_head()),
        expected_runtime_id="runtime.product-api",
    )
    response = request(
        make_app(service),
        "GET",
        "/api/v1/product/runtime/status",
        host="example.invalid:8766",
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden_host"


def _stored_task(
    task_id: str,
    created_at: datetime,
    *,
    storage_revision: int = 1,
    current_run_id: str | None = None,
    runner_kind: Literal["FIXTURE", "PRODUCT"] = "PRODUCT",
) -> StoredTaskRecord:
    task = TaskRecord(
        project_id=PROJECT_ID,
        task_id=task_id,
        snapshot_id=SNAPSHOT_ID,
        goal="The private Task goal is not part of a list summary.",
        acceptance_criteria=("The Task journal is retained.",),
        runner_kind=runner_kind,
        created_at=created_at,
        updated_at=created_at,
    )
    current_run = (
        None
        if current_run_id is None
        else RunScope(
            project_id=PROJECT_ID,
            task_id=task_id,
            run_id=current_run_id,
        )
    )
    return StoredTaskRecord(
        storage_revision=storage_revision,
        task=task,
        current_run=current_run,
    )


def _reviewable_task(resources: FakeResources, task_id: str) -> StoredTaskRecord:
    scope = RunScope(project_id=PROJECT_ID, task_id=task_id, run_id=f"run.{task_id}")
    result_reference = ArtifactReference(artifact_id="artifact.result", scope=scope)
    task = TaskRecord(
        project_id=PROJECT_ID,
        task_id=task_id,
        snapshot_id=SNAPSHOT_ID,
        goal="Review the exact published result.",
        acceptance_criteria=("The result digest matches the user's review.",),
        state="WAITING_FOR_APPROVAL",
        created_at=NOW,
        updated_at=NOW,
        result_artifact_refs=(result_reference,),
        runner_kind="PRODUCT",
    )
    result_record = ArtifactRecord(
        artifact_id=result_reference.artifact_id,
        scope=scope,
        locator="content:result",
        content_sha256="b" * 64,
        byte_count=5,
        media_type="application/json",
        created_at=NOW,
    )
    run = RunRecord(
        scope=scope,
        snapshot_id=SNAPSHOT_ID,
        state="RUNNING",
        created_at=NOW,
        updated_at=NOW,
    )
    resources.execution.runs[scope] = StoredExecutionBundle(
        storage_revision=7,
        bundle=ExecutionBundle(
            snapshot=snapshot(),
            task=task,
            run=run,
            artifacts=(result_record,),
        ),
    )
    stored = StoredTaskRecord(storage_revision=4, task=task, current_run=scope)
    resources.tasks.records[(PROJECT_ID, task_id)] = stored
    return stored


def test_product_task_resume_route_records_sqlite_receipt_and_exact_retry(
    tmp_path: Any,
) -> None:
    service, resources, _ = make_service()
    task = _stored_task("task.product-api.resume", NOW, current_run_id="run.product-api.resume")
    second_task = _stored_task("task.product-api.resume-second", NOW + timedelta(seconds=1))
    resources.tasks.records[(PROJECT_ID, task.task.task_id)] = task
    resources.tasks.records[(PROJECT_ID, second_task.task.task_id)] = second_task
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "product-task-resumes.sqlite")
    resources.task_resumes = store
    app = make_app(service)

    first = resume(app, task.task.task_id, "request.product-api.resume")
    second_scope = resume(app, second_task.task.task_id, "request.product-api.resume")
    retry = resume(app, task.task.task_id, "request.product-api.resume")

    assert first.status_code == 202
    assert first.headers["cache-control"] == "no-store"
    assert first.json() == retry.json()
    assert first.json()["resume"]["delivery_state"] == "QUEUED"
    assert first.json()["resume"]["sequence"] == 1
    assert second_scope.status_code == 202
    assert second_scope.json()["resume"]["sequence"] == 2
    retained = store.get_by_identity(PROJECT_ID, task.task.task_id, "request.product-api.resume")
    retained_second_scope = store.get_by_identity(
        PROJECT_ID, second_task.task.task_id, "request.product-api.resume"
    )
    assert retained is not None
    assert retained_second_scope is not None
    assert retained_second_scope.request.task_id == second_task.task.task_id
    assert retained.request == ProductTaskResumeRequest(
        project_id=PROJECT_ID,
        task_id=task.task.task_id,
        client_request_id="request.product-api.resume",
    )
    assert store.list_queued(PROJECT_ID).items == (retained, retained_second_scope)
    assert resources.tasks.get_calls == [
        (PROJECT_ID, task.task.task_id),
        (PROJECT_ID, second_task.task.task_id),
        (PROJECT_ID, task.task.task_id),
    ]
    assert resources.execution.run_calls == []
    assert resources.submissions.register_calls == 0


def test_product_task_resume_route_refuses_missing_and_fixture_tasks_without_registration(
    tmp_path: Any,
) -> None:
    service, resources, _ = make_service()
    fixture = _stored_task("task.fixture.resume", NOW, runner_kind="FIXTURE")
    resources.tasks.records[(PROJECT_ID, fixture.task.task_id)] = fixture
    store = SQLiteProductTaskResumeStore.initialize(tmp_path / "product-task-resumes.sqlite")
    resources.task_resumes = store
    app = make_app(service)

    missing = resume(app, "task.product-api.missing", "request.product-api.missing")
    foreign_kind = resume(app, fixture.task.task_id, "request.product-api.fixture")

    assert missing.status_code == foreign_kind.status_code == 404
    assert missing.json() == foreign_kind.json()
    assert store.list_queued(PROJECT_ID).items == ()
    assert resources.tasks.get_calls == [
        (PROJECT_ID, "task.product-api.missing"),
        (PROJECT_ID, fixture.task.task_id),
    ]


def test_product_task_resume_route_has_strict_body_and_sanitized_store_failure() -> None:
    service, resources, _ = make_service()
    task = _stored_task("task.product-api.resume", NOW)
    resources.tasks.records[(PROJECT_ID, task.task.task_id)] = task
    resources.task_resumes.error = RuntimeError("private database detail")
    app = make_app(service)
    schema = app.openapi()
    route = schema["paths"]["/api/v1/product/projects/{project_id}/tasks/{task_id}/resume"]["post"]
    body_schema = schema["components"]["schemas"]["ProductTaskResumeBody"]
    response_schema = schema["components"]["schemas"]["ProductTaskResumeResponseBody"]
    receipt_schema = schema["components"]["schemas"]["ProductTaskResumeReceiptBody"]

    assert route["responses"]["202"]["description"] == "Successful Response"
    assert route["responses"]["202"]["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/ProductTaskResumeResponseBody"
    )
    assert body_schema["required"] == ["client_request_id"]
    assert body_schema["additionalProperties"] is False
    assert set(body_schema["properties"]) == {"client_request_id"}
    assert response_schema["additionalProperties"] is False
    assert response_schema["required"] == ["resume"]
    assert receipt_schema["additionalProperties"] is False
    expected_receipt_fields = {
        "project_id",
        "task_id",
        "client_request_id",
        "sequence",
        "delivery_state",
        "recorded_at",
    }
    assert set(receipt_schema["properties"]) == expected_receipt_fields
    assert set(receipt_schema["required"]) == expected_receipt_fields
    invalid = request(
        app,
        "POST",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{task.task.task_id}/resume",
        {"client_request_id": "request.product-api.resume", "private": "secret-value"},
    )
    response = resume(app, task.task.task_id, "request.product-api.resume")

    assert invalid.status_code == 422
    assert "secret-value" not in invalid.content.decode("utf-8")
    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "product_resume_unavailable",
            "message": "the Product Task resume request could not be recorded",
        }
    }
    assert "private database detail" not in response.content.decode("utf-8")
    assert resources.task_resumes.register_calls == [
        ProductTaskResumeRequest(
            project_id=PROJECT_ID,
            task_id=task.task.task_id,
            client_request_id="request.product-api.resume",
        ).canonical_request_json.encode("ascii")
    ]


def test_product_task_cancel_route_records_and_replays_durable_receipt(tmp_path: Any) -> None:
    service, resources, _ = make_service()
    task = _stored_task("task.product-api.cancel", NOW, current_run_id="run.product-api.cancel")
    resources.tasks.records[(PROJECT_ID, task.task.task_id)] = task
    store = SQLiteProductTaskCancellationStore.initialize(
        tmp_path / "product-task-cancellations.sqlite"
    )
    resources.task_cancellations = store
    app = make_app(service)

    first = cancel(app, task.task.task_id, "request.product-api.cancel")
    retry = cancel(app, task.task.task_id, "request.product-api.cancel")
    retained = store.get_by_identity(PROJECT_ID, task.task.task_id, "request.product-api.cancel")

    assert first.status_code == 202
    assert first.headers["cache-control"] == "no-store"
    assert first.json() == retry.json()
    assert first.json()["cancellation"]["sequence"] == 1
    assert first.json()["cancellation"]["request_status"] == "REQUESTED"
    assert set(first.json()["cancellation"]) == {
        "project_id",
        "task_id",
        "client_request_id",
        "sequence",
        "request_status",
        "recorded_at",
    }
    assert retained is not None
    assert retained.request.project_id == PROJECT_ID
    assert retained.request.task_id == task.task.task_id
    assert resources.tasks.get_calls == [
        (PROJECT_ID, task.task.task_id),
        (PROJECT_ID, task.task.task_id),
    ]
    assert resources.tasks.records[(PROJECT_ID, task.task.task_id)] == task
    assert resources.execution.run_calls == []


def test_product_task_cancel_route_refuses_missing_and_fixture_tasks(tmp_path: Any) -> None:
    service, resources, _ = make_service()
    fixture = _stored_task("task.fixture.cancel", NOW, runner_kind="FIXTURE")
    resources.tasks.records[(PROJECT_ID, fixture.task.task_id)] = fixture
    store = SQLiteProductTaskCancellationStore.initialize(
        tmp_path / "product-task-cancellations.sqlite"
    )
    resources.task_cancellations = store
    app = make_app(service)

    missing = cancel(app, "task.product-api.missing", "request.product-api.missing")
    foreign_kind = cancel(app, fixture.task.task_id, "request.product-api.fixture")
    foreign_project = cancel(
        app,
        fixture.task.task_id,
        "request.product-api.foreign-project",
        project_id="project.foreign",
    )

    assert missing.status_code == foreign_kind.status_code == foreign_project.status_code == 404
    assert missing.json() == foreign_kind.json()
    assert missing.json() == foreign_project.json()
    assert store.list_for_task(PROJECT_ID, fixture.task.task_id).requests == ()


def test_product_task_review_route_returns_verified_receipt_and_replays_exact_decision() -> None:
    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review")
    app = make_app(service)

    first = review(app, task.task.task_id)
    retry = review(app, task.task.task_id)

    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-store"
    assert first.json() == retry.json()
    assert task.current_run is not None
    assert first.json()["review"] == {
        "project_id": PROJECT_ID,
        "task_id": task.task.task_id,
        "decision": "APPROVED",
        "task_state": "COMPLETED",
        "task_revision": 5,
        "run_id": task.current_run.run_id,
        "result_artifact_id": "artifact.result",
        "result_artifact_sha256": "b" * 64,
        "head_commit_id": "a" * 40,
        "actor_id": "operator.local",
        "decided_at": NOW.isoformat().replace("+00:00", "Z"),
    }
    assert len(resources.review_runner.calls) == 2
    assert all(call[2] == "operator.local" for call in resources.review_runner.calls)
    assert resources.tasks.records[(PROJECT_ID, task.task.task_id)].review is not None


def test_product_task_review_route_conflicts_on_changed_result_and_rejects_foreign_tasks() -> None:
    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review-conflict")
    fixture = _stored_task(
        "task.fixture.review", NOW, runner_kind="FIXTURE", current_run_id="run.fixture.review"
    )
    resources.tasks.records[(PROJECT_ID, fixture.task.task_id)] = fixture
    app = make_app(service)

    accepted = review(app, task.task.task_id)
    changed_result = review(app, task.task.task_id, result_artifact_sha256="c" * 64)
    changed_decision = review(app, task.task.task_id, decision="REJECTED")
    foreign_kind = review(app, fixture.task.task_id)
    missing = review(app, "task.product-api.missing")

    assert accepted.status_code == 200
    assert changed_result.status_code == 409
    assert changed_result.json()["error"]["code"] == "review_conflict"
    assert changed_decision.status_code == 409
    assert changed_decision.json()["error"]["code"] == "review_conflict"
    assert foreign_kind.status_code == 404
    assert missing.status_code == 404
    assert len(resources.review_runner.calls) == 3


def test_product_task_review_route_returns_failure_after_user_rejection() -> None:
    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review-rejected")

    response = review(make_app(service), task.task.task_id, decision="REJECTED")

    assert response.status_code == 200
    assert response.json()["review"]["decision"] == "REJECTED"
    assert response.json()["review"]["task_state"] == "FAILED"
    assert resources.tasks.records[(PROJECT_ID, task.task.task_id)].task.state == "FAILED"


def test_product_task_review_route_has_strict_body_and_documents_request() -> None:
    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review-strict")
    app = make_app(service)
    response = review(app, task.task.task_id, extra={"actor_id": "operator.attacker"})

    assert response.status_code == 422
    assert not resources.review_runner.calls
    operation = app.openapi()["paths"][
        "/api/v1/product/projects/{project_id}/tasks/{task_id}/review"
    ]["post"]
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert request_schema["$ref"] == "#/components/schemas/ProductTaskReviewBody"
    assert "ProductTaskReviewBody" in product_api.__all__


def test_product_task_review_route_maps_a_busy_runner_to_retryable_conflict() -> None:
    from agent_harness.core.product_runner_types import RunnerBusy

    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review-busy")
    resources.review_runner.error = RunnerBusy("private lock detail")

    response = review(make_app(service), task.task.task_id)

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "review_busy"
    assert "private lock detail" not in response.content.decode()


def test_product_task_review_route_maps_unavailable_task_store_to_retryable_conflict() -> None:
    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review-store-busy")
    resources.tasks.error = StorageUnavailable("Task database is busy or unavailable")

    response = review(make_app(service), task.task.task_id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "review_busy"


def test_product_task_review_route_refuses_mismatched_closure_evidence() -> None:
    service, resources, _ = make_service()
    task = _reviewable_task(resources, "task.product-api.review-bad-closure")
    resources.review_runner.closure_revision_delta = 1

    response = review(make_app(service), task.task.task_id)

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_unavailable"
    assert "run_storage_revision" not in response.content.decode()


def test_product_task_cancel_route_has_strict_body_and_sanitized_store_failure() -> None:
    service, resources, _ = make_service()
    task = _stored_task("task.product-api.cancel", NOW)
    resources.tasks.records[(PROJECT_ID, task.task.task_id)] = task
    resources.task_cancellations.error = RuntimeError("private database detail")
    app = make_app(service)
    schema = app.openapi()
    route = schema["paths"]["/api/v1/product/projects/{project_id}/tasks/{task_id}/cancel"]["post"]
    body_schema = schema["components"]["schemas"]["ProductTaskCancellationBody"]
    response_schema = schema["components"]["schemas"]["ProductTaskCancellationResponseBody"]
    receipt_schema = schema["components"]["schemas"]["ProductTaskCancellationReceiptBody"]

    assert route["responses"]["202"]["description"] == "Successful Response"
    assert body_schema["required"] == ["client_request_id"]
    assert body_schema["additionalProperties"] is False
    assert set(body_schema["properties"]) == {"client_request_id"}
    assert route["responses"]["202"]["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/ProductTaskCancellationResponseBody"
    )
    assert response_schema["additionalProperties"] is False
    assert response_schema["required"] == ["cancellation"]
    expected_receipt_fields = {
        "project_id",
        "task_id",
        "client_request_id",
        "sequence",
        "request_status",
        "recorded_at",
    }
    assert set(receipt_schema["properties"]) == expected_receipt_fields
    assert set(receipt_schema["required"]) == expected_receipt_fields
    assert {
        "ProductTaskApiCompositionError",
        "ProductTaskApiError",
        "ProductTaskResumeBody",
        "ProductTaskResumeReceiptBody",
        "ProductTaskResumeResponseBody",
        "ProductTaskSnapshotBinding",
        "ProductTaskSnapshotSelector",
        "ProductTaskSubmissionBody",
        "ProductTaskSubmissionService",
        "install_product_api",
        "open_existing_product_task_submission_service",
    }.issubset(set(product_api.__all__))
    assert {
        "ProductTaskCancellationBody",
        "ProductTaskCancellationReceiptBody",
        "ProductTaskCancellationResponseBody",
    }.issubset(set(product_api.__all__))
    invalid = request(
        app,
        "POST",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{task.task.task_id}/cancel",
        {"client_request_id": "request.product-api.cancel", "unexpected": "secret-value"},
    )
    response = cancel(app, task.task.task_id, "request.product-api.cancel")

    assert invalid.status_code == 422
    assert response.status_code == 503
    assert response.json() == {
        "error": {
            "code": "product_cancellation_unavailable",
            "message": "the Product Task cancellation request could not be recorded",
        }
    }
    assert "private database detail" not in response.content.decode("utf-8")


def test_product_task_list_returns_bounded_project_pages_and_scoped_cursor() -> None:
    service, resources, _ = make_service()
    first_task = _stored_task(
        "task.product-api.first",
        NOW,
        storage_revision=3,
        current_run_id="run.product-api.first",
    )
    first_task = first_task.model_copy(
        update={"task": first_task.task.model_copy(update={"display_title": "Review patch"})}
    )
    second_task = _stored_task("task.product-api.second", NOW + timedelta(seconds=1))
    cursor = TaskPageCursor(
        project_id=PROJECT_ID,
        created_at_us=int(NOW.timestamp() * 1_000_000),
        task_id=first_task.task.task_id,
    )
    resources.tasks.pages = {
        None: TaskPage(items=(first_task,), next_cursor=cursor),
        first_task.task.task_id: TaskPage(items=(second_task,)),
    }
    app = make_app(service)
    endpoint = f"/api/v1/product/projects/{PROJECT_ID}/tasks"

    first = request(app, "GET", f"{endpoint}?limit=1")
    first_body = first.json()
    token = first_body["next_cursor"]
    second = request(app, "GET", f"{endpoint}?limit=1&cursor={token}")

    assert first.status_code == second.status_code == 200
    assert first.headers["cache-control"] == second.headers["cache-control"] == "no-store"
    assert first_body["tasks"] == [
        {
            "project_id": PROJECT_ID,
            "task_id": first_task.task.task_id,
            "display_title": "Review patch",
            "task_state": "PENDING",
            "task_revision": 3,
            "current_run_id": "run.product-api.first",
            "created_at": NOW.isoformat().replace("+00:00", "Z"),
            "updated_at": NOW.isoformat().replace("+00:00", "Z"),
            "finished_at": None,
        }
    ]
    assert "goal" not in first_body["tasks"][0]
    assert token
    assert second.json()["tasks"][0]["task_id"] == second_task.task.task_id
    assert second.json()["next_cursor"] is None
    assert resources.tasks.calls == [
        (PROJECT_ID, None, 1),
        (PROJECT_ID, cursor, 1),
    ]
    assert resources.validate_calls == 2
    assert resources.submissions.register_calls == 0


@pytest.mark.parametrize(
    ("query", "expected_code"),
    [
        ("limit=0", "invalid_page_size"),
        ("limit=129", "invalid_page_size"),
        ("limit=1&limit=2", "invalid_query"),
        ("unknown=1", "invalid_query"),
        ("cursor=invalid!", "invalid_cursor"),
        ("x" * 1025, "invalid_query"),
    ],
)
def test_product_task_list_rejects_invalid_query_without_store_reads(
    query: str, expected_code: str
) -> None:
    service, resources, _ = make_service()
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks?{query}",
    )

    assert response.status_code == 400
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == expected_code
    assert resources.validate_calls == 0
    assert resources.tasks.calls == []


def test_product_task_list_hides_foreign_projects_and_cursor_scope() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    foreign = request(
        app,
        "GET",
        "/api/v1/product/projects/project.foreign/tasks",
    )
    foreign_cursor = product_api._encode_task_page_cursor(
        TaskPageCursor(project_id="project.foreign", created_at_us=0, task_id="task.foreign")
    )
    cursor_response = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks?cursor={foreign_cursor}",
    )

    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "not_found"
    assert cursor_response.status_code == 400
    assert cursor_response.json()["error"]["code"] == "invalid_cursor"
    assert resources.tasks.calls == []


def test_product_task_list_sanitizes_unreadable_or_non_product_store_pages() -> None:
    service, resources, _ = make_service()
    resources.tasks.error = RuntimeError("/private/database/path")
    app = make_app(service)
    endpoint = f"/api/v1/product/projects/{PROJECT_ID}/tasks"
    unreadable = request(app, "GET", endpoint)

    foreign_task = TaskRecord(
        project_id="project.foreign",
        task_id="task.foreign",
        snapshot_id=SNAPSHOT_ID,
        goal="Foreign Task",
        acceptance_criteria=("Hidden",),
        runner_kind="PRODUCT",
        created_at=NOW,
        updated_at=NOW,
    )
    resources.tasks.error = None
    resources.tasks.pages[None] = TaskPage(
        items=(StoredTaskRecord(storage_revision=1, task=foreign_task),)
    )
    foreign_page = request(app, "GET", endpoint)

    fixture_task = TaskRecord(
        project_id=PROJECT_ID,
        task_id="task.fixture",
        snapshot_id=SNAPSHOT_ID,
        goal="Fixture Task",
        acceptance_criteria=("Hidden",),
        created_at=NOW,
        updated_at=NOW,
    )
    resources.tasks.pages[None] = TaskPage(
        items=(StoredTaskRecord(storage_revision=1, task=fixture_task),)
    )
    fixture_page = request(app, "GET", endpoint)

    task_with_foreign_run = _stored_task(
        "task.product-api.foreign-run", NOW, current_run_id="run.product-api.foreign-run"
    ).model_copy(
        update={
            "current_run": RunScope(
                project_id=PROJECT_ID,
                task_id="task.product-api.other",
                run_id="run.product-api.foreign-run",
            )
        }
    )
    resources.tasks.pages[None] = TaskPage(items=(task_with_foreign_run,))
    foreign_run_page = request(app, "GET", endpoint)

    for response in (unreadable, foreign_page, fixture_page, foreign_run_page):
        assert response.status_code == 503
        assert response.headers["cache-control"] == "no-store"
        assert "/private/database/path" not in response.content.decode()
        assert response.json()["error"]["code"] == "product_storage_unavailable"


def test_product_task_list_openapi_documents_bounded_page_and_cursor() -> None:
    service, _, _ = make_service()
    operation = make_app(service).openapi()["paths"]["/api/v1/product/projects/{project_id}/tasks"][
        "get"
    ]
    parameters = {item["name"]: item for item in operation["parameters"]}

    assert parameters["limit"]["schema"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 128,
        "default": 50,
    }
    assert parameters["cursor"]["schema"] == {
        "type": "string",
        "minLength": 1,
        "maxLength": 512,
    }


def _detail_task(
    *,
    task_id: str = "task.product-api.detail",
    run_id: str = "run.product-api.detail",
    with_run: bool = True,
) -> StoredTaskRecord:
    scope = RunScope(project_id=PROJECT_ID, task_id=task_id, run_id=run_id)
    task = TaskRecord(
        project_id=PROJECT_ID,
        task_id=task_id,
        snapshot_id=SNAPSHOT_ID,
        goal="Return the authoritative Task details.",
        constraints=("Do not reveal private paths.",),
        acceptance_criteria=("Use exact journal evidence.",),
        runner_kind="PRODUCT",
        created_at=NOW,
        updated_at=NOW,
    )
    return StoredTaskRecord(
        storage_revision=4,
        task=task,
        current_run=scope if with_run else None,
    )


def _detail_run(
    stored: StoredTaskRecord,
    artifact: ArtifactRecord | None = None,
    *,
    artifacts: tuple[ArtifactRecord, ...] | None = None,
) -> StoredExecutionBundle:
    assert stored.current_run is not None
    bundle_artifacts = (
        artifacts if artifacts is not None else (() if artifact is None else (artifact,))
    )
    return StoredExecutionBundle(
        storage_revision=7,
        bundle=ExecutionBundle(
            snapshot=snapshot(),
            task=stored.task,
            run=RunRecord(
                scope=stored.current_run,
                snapshot_id=SNAPSHOT_ID,
                state="RUNNING",
                created_at=NOW,
                updated_at=NOW,
            ),
            artifacts=bundle_artifacts,
        ),
    )


def _detail_artifact(
    stored: StoredTaskRecord,
    artifact_id: str,
    *,
    run_id: str | None = None,
    digest: str = "b" * 64,
    byte_count: int = 17,
    media_type: str | None = "text/plain",
) -> ArtifactRecord:
    scope = RunScope(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        run_id=run_id
        or (stored.current_run.run_id if stored.current_run else "run.product-api.prior"),
    )
    return ArtifactRecord(
        artifact_id=artifact_id,
        scope=scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=byte_count,
        media_type=media_type,
        created_at=NOW,
    )


def _review_target_case(
    resources: FakeResources,
    task_id: str,
    *,
    result_references: tuple[ArtifactReference, ...],
    artifact_records: tuple[ArtifactRecord, ...],
    validation_references: tuple[ArtifactReference, ...] = (),
    task_state: TaskState = "WAITING_FOR_APPROVAL",
    with_run: bool = True,
    review: TaskReviewDecision | None = None,
) -> StoredTaskRecord:
    stored = _detail_task(task_id=task_id, with_run=with_run)
    task = stored.task.model_copy(
        update={
            "state": task_state,
            "result_artifact_refs": result_references,
            "validation_artifact_refs": validation_references,
        }
    )
    stored = stored.model_copy(update={"task": task, "review": review})
    resources.tasks.records[(PROJECT_ID, task_id)] = stored
    if stored.current_run is not None:
        current_run_artifacts = {
            artifact.artifact_id: artifact
            for artifact in artifact_records
            if artifact.scope == stored.current_run
        }
        resources.execution.runs[stored.current_run] = _detail_run(
            stored, artifacts=tuple(current_run_artifacts.values())
        )
    for artifact in artifact_records:
        resources.execution.artifacts[
            (
                artifact.scope.project_id,
                artifact.scope.task_id,
                artifact.scope.run_id,
                artifact.artifact_id,
            )
        ] = artifact
    return stored


def _review_report_case(
    resources: FakeResources,
    *,
    task_id: str = "task.product-api.report",
    content: bytes | None = None,
) -> tuple[StoredTaskRecord, ArtifactRecord, bytes]:
    stored = _detail_task(task_id=task_id)
    report_content = content or encode_change_report(
        ProductChangeReport(
            project_id=PROJECT_ID,
            task_id=task_id,
            branch_name="feature/report",
            base_commit_id="a" * 40,
            head_commit_id="b" * 40,
            diff_stat="1 file changed",
            final_message="Published change summary",
        )
    )
    record = _detail_artifact(
        stored,
        "artifact.product-api.report",
        run_id=stored.current_run.run_id if stored.current_run else None,
        digest=hashlib.sha256(report_content).hexdigest(),
        byte_count=len(report_content),
        media_type="application/json",
    )
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=record.scope)
    stored = _review_target_case(
        resources,
        task_id,
        result_references=(reference,),
        artifact_records=(record,),
    )
    key = (PROJECT_ID, task_id, record.scope.run_id, record.artifact_id)
    resources.artifacts.contents[key] = report_content
    return stored, record, report_content


def test_product_task_detail_returns_exact_task_run_and_declared_artifact_metadata() -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    stored = stored.model_copy(
        update={"task": stored.task.model_copy(update={"display_title": "Review patch"})}
    )
    assert stored.current_run is not None
    run_scope = stored.current_run
    artifact = ArtifactRecord(
        artifact_id="artifact.product-api.result",
        scope=RunScope(
            project_id=PROJECT_ID, task_id=stored.task.task_id, run_id="run.product-api.old"
        ),
        locator="private/path/must/not/escape",
        content_sha256="a" * 64,
        byte_count=17,
        media_type="text/plain",
        created_at=NOW,
    )
    task = stored.task.model_copy(
        update={
            "result_artifact_refs": (
                ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope),
            )
        }
    )
    stored = stored.model_copy(update={"task": task})
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    original_bundle = _detail_run(stored)
    steps = tuple(
        StepRecord(
            step_id=f"step.{number}",
            scope=run_scope,
            description="Private step description",
            agent_id=AGENT_ID if number == 32 else None,
            state="FAILED" if number == 32 else "PENDING",
            end_reason="QUOTA" if number == 32 else None,
            created_at=NOW,
            updated_at=NOW,
            finished_at=NOW if number == 32 else None,
        )
        for number in range(33)
    )
    attempts = tuple(
        AttemptRecord(
            attempt_id=f"attempt.{number}",
            scope=run_scope,
            step_id="step.32",
            agent_id=AGENT_ID,
            provider_id="provider.fake",
            profile_id="profile.fake",
            attempt_number=number,
            outcome="UNKNOWN" if number == 10 else "SUCCEEDED",
            created_at=NOW,
            updated_at=NOW,
            started_at=NOW,
            finished_at=None if number == 10 else NOW,
        )
        for number in range(10, 0, -1)
    )
    resources.execution.runs[run_scope] = StoredExecutionBundle(
        storage_revision=original_bundle.storage_revision,
        bundle=ExecutionBundle(
            snapshot=original_bundle.bundle.snapshot,
            task=original_bundle.bundle.task,
            run=original_bundle.bundle.run,
            steps=steps,
            attempts=attempts,
        ),
    )
    resources.execution.artifacts[
        (PROJECT_ID, stored.task.task_id, artifact.scope.run_id, artifact.artifact_id)
    ] = artifact

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["task"] == {
        "project_id": PROJECT_ID,
        "task_id": stored.task.task_id,
        "snapshot_id": SNAPSHOT_ID,
        "goal": stored.task.goal,
        "display_title": "Review patch",
        "constraints": ["Do not reveal private paths."],
        "acceptance_criteria": ["Use exact journal evidence."],
        "state": "PENDING",
        "revision": 4,
        "created_at": NOW.isoformat().replace("+00:00", "Z"),
        "updated_at": NOW.isoformat().replace("+00:00", "Z"),
        "finished_at": None,
    }
    assert body["current_run"] == {
        "run_id": run_scope.run_id,
        "state": "RUNNING",
        "storage_revision": 7,
        "created_at": NOW.isoformat().replace("+00:00", "Z"),
        "updated_at": NOW.isoformat().replace("+00:00", "Z"),
        "finished_at": None,
    }
    progress = body["current_run_progress"]
    assert progress["run_id"] == run_scope.run_id
    assert progress["storage_revision"] == 7
    assert progress["step_count"] == 33
    assert [step["step_id"] for step in progress["steps"]] == [
        f"step.{number}" for number in range(1, 33)
    ]
    assert progress["steps"][0] == {
        "step_id": "step.1",
        "state": "PENDING",
        "end_reason": None,
        "role": None,
        "agent": None,
        "updated_at": NOW.isoformat().replace("+00:00", "Z"),
        "attempt_count": 0,
        "attempts": [],
    }
    assert progress["steps"][-1] == {
        "step_id": "step.32",
        "state": "FAILED",
        "end_reason": "QUOTA",
        "role": "Developer",
        "agent": "Developer agent",
        "updated_at": NOW.isoformat().replace("+00:00", "Z"),
        "attempt_count": 10,
        "attempts": [
            {
                "attempt_id": f"attempt.{number}",
                "attempt_number": number,
                "outcome": "UNKNOWN" if number == 10 else "SUCCEEDED",
                "provider_id": "provider.fake",
                "profile_id": "profile.fake",
                "started_at": NOW.isoformat().replace("+00:00", "Z"),
                "finished_at": None if number == 10 else NOW.isoformat().replace("+00:00", "Z"),
            }
            for number in range(3, 11)
        ],
    }
    assert body["artifacts"] == [
        {
            "artifact_id": artifact.artifact_id,
            "run_id": artifact.scope.run_id,
            "sha256": "a" * 64,
            "byte_count": 17,
            "media_type": "text/plain",
            "created_at": NOW.isoformat().replace("+00:00", "Z"),
            "category": "RESULT",
        }
    ]
    assert body["evidence"] == {
        "task_journal_revision": 4,
        "current_run_storage_revision": 7,
    }
    assert body["review_target"] is None
    assert "locator" not in response.content.decode()
    assert "private/path" not in response.content.decode()
    assert "Private step description" not in response.content.decode()
    assert "Product API fixture instructions" not in response.content.decode()
    assert resources.validate_calls == 1
    assert resources.tasks.get_calls == [(PROJECT_ID, stored.task.task_id)]
    assert resources.execution.run_calls == [stored.current_run]
    assert len(resources.execution.artifact_calls) == 1
    assert resources.submissions.register_calls == 0


def test_product_task_detail_exposes_last_current_run_result_as_review_target() -> None:
    service, resources, _ = make_service()
    stored = _detail_task(task_id="task.product-api.review-target-last")
    assert stored.current_run is not None
    earlier = _detail_artifact(
        stored,
        "artifact.result.earlier",
        run_id="run.product-api.prior",
        digest="a" * 64,
        byte_count=11,
    )
    selected = _detail_artifact(
        stored,
        "artifact.result.selected",
        digest="b" * 64,
        byte_count=29,
        media_type="application/json",
    )
    validation = _detail_artifact(
        stored,
        "artifact.validation.current",
        digest="c" * 64,
        byte_count=37,
        media_type="text/plain",
    )
    earlier_ref = ArtifactReference(artifact_id=earlier.artifact_id, scope=earlier.scope)
    selected_ref = ArtifactReference(artifact_id=selected.artifact_id, scope=selected.scope)
    validation_ref = ArtifactReference(artifact_id=validation.artifact_id, scope=validation.scope)
    _review_target_case(
        resources,
        stored.task.task_id,
        result_references=(earlier_ref, selected_ref),
        validation_references=(validation_ref,),
        artifact_records=(earlier, selected, validation),
    )

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 200
    assert response.json()["review_target"] == {
        "run_id": stored.current_run.run_id,
        "artifact_id": selected.artifact_id,
        "sha256": "b" * 64,
        "byte_count": 29,
        "media_type": "application/json",
    }
    assert resources.artifacts.read_calls == []
    assert resources.review_runner.calls == []


def test_product_task_detail_review_target_accepts_same_reference_in_both_categories() -> None:
    service, resources, _ = make_service()
    stored = _detail_task(task_id="task.product-api.review-target-duplicate-ref")
    assert stored.current_run is not None
    artifact = _detail_artifact(stored, "artifact.result.same-run")
    reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
    _review_target_case(
        resources,
        stored.task.task_id,
        result_references=(reference,),
        validation_references=(reference,),
        artifact_records=(artifact,),
    )

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 200
    assert response.json()["review_target"] == {
        "run_id": stored.current_run.run_id,
        "artifact_id": artifact.artifact_id,
        "sha256": "b" * 64,
        "byte_count": 17,
        "media_type": "text/plain",
    }


def test_product_task_detail_hides_ambiguous_cross_run_review_target() -> None:
    service, resources, _ = make_service()
    stored = _detail_task(task_id="task.product-api.review-target-ambiguous")
    assert stored.current_run is not None
    selected = _detail_artifact(stored, "artifact.result.same-id")
    other_run = _detail_artifact(
        stored,
        selected.artifact_id,
        run_id="run.product-api.prior",
        digest="c" * 64,
    )
    selected_ref = ArtifactReference(artifact_id=selected.artifact_id, scope=selected.scope)
    other_ref = ArtifactReference(artifact_id=other_run.artifact_id, scope=other_run.scope)
    _review_target_case(
        resources,
        stored.task.task_id,
        result_references=(selected_ref,),
        validation_references=(other_ref,),
        artifact_records=(selected, other_run),
    )

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 200
    assert response.json()["review_target"] is None
    assert {item["run_id"] for item in response.json()["artifacts"]} == {
        stored.current_run.run_id,
        "run.product-api.prior",
    }


@pytest.mark.parametrize(
    "case",
    ["not_waiting", "no_result", "no_current_run", "last_result_other_run", "retained_review"],
)
def test_product_task_detail_hides_review_target_without_exact_eligibility(case: str) -> None:
    service, resources, _ = make_service()
    stored = _detail_task(
        task_id=f"task.product-api.review-target-{case}", with_run=case != "no_current_run"
    )
    current = stored.current_run
    current_run_id = current.run_id if current is not None else "run.product-api.prior"
    selected_run_id = "run.product-api.prior" if case == "last_result_other_run" else current_run_id
    artifact = _detail_artifact(
        stored,
        "artifact.result.target",
        run_id=selected_run_id,
    )
    reference = ArtifactReference(artifact_id=artifact.artifact_id, scope=artifact.scope)
    result_references = () if case == "no_result" else (reference,)
    state: TaskState = "RUNNING" if case == "not_waiting" else "WAITING_FOR_APPROVAL"
    review = None
    if case == "retained_review":
        review = TaskReviewDecision(
            decision="APPROVED",
            actor_id="operator.local",
            decided_at=NOW,
            result_artifact=reference,
            result_artifact_sha256=artifact.content_sha256,
            head_commit_id="a" * 40,
        )
    stored = _review_target_case(
        resources,
        stored.task.task_id,
        result_references=result_references,
        artifact_records=() if case == "no_result" else (artifact,),
        task_state=state,
        with_run=case != "no_current_run",
        review=review,
    )

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 200
    assert response.json()["review_target"] is None
    if case == "no_current_run":
        assert "current_run_progress" not in response.json()
        assert resources.execution.run_calls == []
    if case == "retained_review":
        assert stored.review is not None
        assert stored.closure is None


def test_product_review_post_revalidates_read_target_and_preserves_exact_retry() -> None:
    service, resources, _ = make_service()
    stored = _detail_task(task_id="task.product-api.review-target-changed")
    assert stored.current_run is not None
    original = _detail_artifact(stored, "artifact.result.original", digest="b" * 64)
    original_ref = ArtifactReference(artifact_id=original.artifact_id, scope=original.scope)
    stored = _review_target_case(
        resources,
        stored.task.task_id,
        result_references=(original_ref,),
        artifact_records=(original,),
    )
    review_scope = stored.current_run
    assert review_scope is not None
    app = make_app(service)
    initial_detail = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )
    old_target = initial_detail.json()["review_target"]
    assert old_target == {
        "run_id": review_scope.run_id,
        "artifact_id": original.artifact_id,
        "sha256": original.content_sha256,
        "byte_count": original.byte_count,
        "media_type": original.media_type,
    }

    changed = _detail_artifact(stored, "artifact.result.changed", digest="c" * 64)
    changed_ref = ArtifactReference(artifact_id=changed.artifact_id, scope=changed.scope)
    updated_task = stored.task.model_copy(update={"result_artifact_refs": (changed_ref,)})
    updated_stored = stored.model_copy(update={"task": updated_task, "storage_revision": 5})
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = updated_stored
    resources.execution.runs[review_scope] = _detail_run(
        updated_stored, artifacts=(original, changed)
    )
    resources.execution.artifacts[
        (PROJECT_ID, stored.task.task_id, changed.scope.run_id, changed.artifact_id)
    ] = changed

    stale_decision = review(
        app,
        stored.task.task_id,
        result_artifact_id=old_target["artifact_id"],
        result_artifact_sha256=old_target["sha256"],
    )
    current_detail = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )
    new_target = current_detail.json()["review_target"]
    accepted = review(
        app,
        stored.task.task_id,
        result_artifact_id=new_target["artifact_id"],
        result_artifact_sha256=new_target["sha256"],
    )
    exact_retry = review(
        app,
        stored.task.task_id,
        result_artifact_id=new_target["artifact_id"],
        result_artifact_sha256=new_target["sha256"],
    )
    closed_detail = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert stale_decision.status_code == 409
    assert stale_decision.json()["error"]["code"] == "review_conflict"
    assert current_detail.status_code == 200
    assert new_target["artifact_id"] == changed.artifact_id
    assert accepted.status_code == exact_retry.status_code == 200
    assert accepted.json() == exact_retry.json()
    assert closed_detail.status_code == 200
    assert closed_detail.json()["review_target"] is None


def test_product_task_detail_hides_absent_foreign_and_fixture_tasks_identically() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    absent = request(app, "GET", f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.absent")
    foreign_project = request(
        app, "GET", "/api/v1/product/projects/project.foreign/tasks/task.hidden"
    )
    foreign = _detail_task(task_id="task.foreign")
    resources.tasks.records[(PROJECT_ID, "task.foreign")] = foreign.model_copy(
        update={"task": foreign.task.model_copy(update={"project_id": "project.foreign"})}
    )
    foreign_task = request(app, "GET", f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.foreign")
    fixture = _detail_task(task_id="task.fixture").model_copy(
        update={
            "task": _detail_task(task_id="task.fixture").task.model_copy(
                update={"runner_kind": "FIXTURE"}
            )
        }
    )
    resources.tasks.records[(PROJECT_ID, "task.fixture")] = fixture
    fixture_task = request(app, "GET", f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.fixture")

    for response in (absent, foreign_project, foreign_task, fixture_task):
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == absent.json()
    assert resources.execution.run_calls == []
    assert resources.execution.artifact_calls == []


def test_product_task_detail_validates_ids_and_current_project_role_before_task_read() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    invalid_id = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/bad%20id",
    )
    resources.bindings = (FakeBinding(project_id=PROJECT_ID, role_id="role.unbound"),)
    invalid_binding = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.any",
    )

    assert invalid_id.status_code == 422
    assert invalid_id.headers["cache-control"] == "no-store"
    assert invalid_binding.status_code == 404
    assert invalid_binding.headers["cache-control"] == "no-store"
    assert resources.tasks.get_calls == []


@pytest.mark.parametrize("run_mode", ["missing", "mismatched", "task_inputs"])
def test_product_task_detail_refuses_missing_or_mismatched_current_run(run_mode: str) -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    if run_mode == "mismatched":
        assert stored.current_run is not None
        different = RunScope(project_id=PROJECT_ID, task_id=stored.task.task_id, run_id="run.other")
        resources.execution.runs[stored.current_run] = _detail_run(
            stored.model_copy(update={"current_run": different})
        )
    elif run_mode == "task_inputs":
        mismatched_task = stored.task.model_copy(update={"goal": "Changed goal"})
        mismatched_stored = stored.model_copy(update={"task": mismatched_task})
        assert stored.current_run is not None
        resources.execution.runs[stored.current_run] = _detail_run(mismatched_stored)
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_storage_unavailable"
    assert "/" not in response.content.decode()


def test_product_task_detail_refuses_missing_declared_artifact_history() -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    assert stored.current_run is not None
    artifact_ref = ArtifactReference(
        artifact_id="artifact.product-api.missing",
        scope=RunScope(
            project_id=PROJECT_ID,
            task_id=stored.task.task_id,
            run_id="run.product-api.prior",
        ),
    )
    stored = stored.model_copy(
        update={
            "task": stored.task.model_copy(update={"validation_artifact_refs": (artifact_ref,)})
        }
    )
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    assert stored.current_run is not None
    resources.execution.runs[stored.current_run] = _detail_run(stored)
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_storage_unavailable"
    assert len(resources.execution.artifact_calls) == 1


def test_product_task_detail_refuses_129_declared_artifacts_before_history_scan() -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    assert stored.current_run is not None
    references = tuple(
        ArtifactReference(
            artifact_id=f"artifact.product-api.bound-{index}",
            scope=RunScope(
                project_id=PROJECT_ID,
                task_id=stored.task.task_id,
                run_id="run.product-api.prior",
            ),
        )
        for index in range(129)
    )
    stored = stored.model_copy(
        update={"task": stored.task.model_copy(update={"result_artifact_refs": references})}
    )
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    assert stored.current_run is not None
    resources.execution.runs[stored.current_run] = _detail_run(stored)

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_storage_unavailable"
    assert resources.execution.artifact_calls == []


@pytest.mark.parametrize("history_mode", ["foreign_reference", "mismatched_history"])
def test_product_task_detail_refuses_foreign_or_mismatched_artifact_history(
    history_mode: str,
) -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    assert stored.current_run is not None
    if history_mode == "foreign_reference":
        reference = ArtifactReference(
            artifact_id="artifact.product-api.foreign",
            scope=RunScope(
                project_id="project.foreign",
                task_id=stored.task.task_id,
                run_id="run.product-api.prior",
            ),
        )
    else:
        reference = ArtifactReference(
            artifact_id="artifact.product-api.mismatch",
            scope=RunScope(
                project_id=PROJECT_ID,
                task_id=stored.task.task_id,
                run_id="run.product-api.prior",
            ),
        )
    task_with_reference = stored.task.model_copy(update={"result_artifact_refs": (reference,)})
    stored = stored.model_copy(update={"task": task_with_reference})
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    assert stored.current_run is not None
    resources.execution.runs[stored.current_run] = _detail_run(_detail_task())
    if history_mode == "mismatched_history":
        resources.execution.artifacts[
            (
                PROJECT_ID,
                stored.task.task_id,
                reference.scope.run_id,
                reference.artifact_id,
            )
        ] = ArtifactRecord(
            artifact_id=reference.artifact_id,
            scope=RunScope(
                project_id=PROJECT_ID,
                task_id=stored.task.task_id,
                run_id="run.product-api.different",
            ),
            locator="private/path/never-returned",
            content_sha256="b" * 64,
            byte_count=3,
            media_type="text/plain",
            created_at=NOW,
        )

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_storage_unavailable"
    assert "private/path" not in response.content.decode()
    if history_mode == "foreign_reference":
        assert resources.execution.artifact_calls == []
    else:
        assert len(resources.execution.artifact_calls) == 1


@pytest.mark.parametrize("failing_store", ["task", "run"])
def test_product_task_detail_sanitizes_store_read_exceptions(failing_store: str) -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    if failing_store == "task":
        resources.tasks.error = RuntimeError("/private/task-store.sqlite")
    else:
        assert stored.current_run is not None
        resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
        resources.execution.run_error = RuntimeError("/private/execution-store.sqlite")

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_storage_unavailable"
    assert "/private/" not in response.content.decode()


def test_product_task_detail_openapi_documents_read_only_route() -> None:
    service, _, _ = make_service()
    paths = make_app(service).openapi()["paths"]
    operation = paths["/api/v1/product/projects/{project_id}/tasks/{task_id}"]["get"]

    assert operation["summary"] == "Read one Product Task"
    assert {item["name"] for item in operation["parameters"]} == {"project_id", "task_id"}


def _review_report_path(task_id: str, record: ArtifactRecord, *, query: str | None = None) -> str:
    selectors = (
        f"run_id={record.scope.run_id}&artifact_id={record.artifact_id}"
        f"&sha256={record.content_sha256}"
        if query is None
        else query
    )
    return f"/api/v1/product/projects/{PROJECT_ID}/tasks/{task_id}/review-report?{selectors}"


def test_product_review_report_returns_exact_canonical_current_target() -> None:
    service, resources, _ = make_service()
    stored, record, content = _review_report_case(resources)

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "target": {
            "run_id": record.scope.run_id,
            "artifact_id": record.artifact_id,
            "sha256": record.content_sha256,
            "byte_count": len(content),
            "media_type": "application/json",
        },
        "report": {
            "schema_version": 1,
            "report_kind": "PRODUCT_CHANGE_REPORT",
            "project_id": PROJECT_ID,
            "task_id": stored.task.task_id,
            "branch_name": "feature/report",
            "base_commit_id": "a" * 40,
            "head_commit_id": "b" * 40,
            "diff_stat": "1 file changed",
            "final_message": "Published change summary",
        },
    }
    assert len(resources.artifacts.read_calls) == 1
    assert resources.review_runner.calls == []
    assert resources.submissions.register_calls == 0


def test_explicit_drupal_rollout_checks_the_verified_product_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}

    def git(*args: str) -> str:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=t@example.com",
                *args,
            ],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    git("init", "-q", "-b", "main")
    plugin = repo / "module/src/Plugin/rest/resource/Test.php"
    plugin.parent.mkdir(parents=True)
    plugin.write_text('/** @RestResource(id = "sample") */')
    git("add", ".")
    git("commit", "-qm", "plugin")
    target = git("rev-parse", "HEAD")
    state_root = tmp_path / "state"
    state_root.mkdir()
    workspaces = WorkspaceManager(
        state_root,
        ProjectRepositorySettings(PROJECT_ID, repo, "main"),
        WorkspaceSettings(path=os.environ["PATH"]),
        project_namespace=PROJECT_ID,
    )
    task_id = "task.product-api.report"
    workspaces.create(task_id)
    workspace = workspaces.resolve("task-workspace:" + task_id)
    (workspace / plugin.relative_to(repo)).unlink()
    candidate = workspaces.checkpoint(task_id, "remove plugin")
    runner = ProductRunner.__new__(ProductRunner)
    runner._project_id = PROJECT_ID
    runner._workspaces = workspaces
    service, resources, _ = make_service()
    resources.bindings = (FakeBinding(PROJECT_ID, ROLE_ID, runner),)
    content = encode_change_report(
        ProductChangeReport(
            project_id=PROJECT_ID,
            task_id=task_id,
            branch_name="feature/report",
            base_commit_id=target,
            head_commit_id=candidate,
            diff_stat="1 file changed",
            final_message="done",
        )
    )
    stored, record, _ = _review_report_case(resources, content=content)
    path = f"/api/v1/product/projects/{PROJECT_ID}/tasks/{task_id}/drupal-rest-rollout"
    body = {
        "run_id": record.scope.run_id,
        "artifact_id": record.artifact_id,
        "sha256": record.content_sha256,
        "target_commit": target,
    }
    response = request(make_app(service), "POST", path, body)
    assert response.status_code == 200
    result = response.json()
    assert result["result"]["candidate_commit"] == candidate
    assert result["result"]["target_commit"] == target
    assert result["result"]["task_id"] == stored.task.task_id
    assert result["requires_deployment_review"] is True
    assert result["result"]["deleted_plugins"][0]["plugin_id"] == "sample"
    assert not result["active_site_checked"] and not result["php_checks_run"]
    assert not result["sonar_checked"]
    bad = dict(body, sha256="0" * 64)
    assert request(make_app(service), "POST", path, bad).status_code == 409
    assert (
        request(make_app(service), "POST", path, dict(body, target_commit="main")).status_code
        == 422
    )

    original = runner.inspect_drupal_rest_removals

    def changed_during_check(*args: Any) -> Any:
        result = original(*args)
        key = (PROJECT_ID, task_id)
        current = resources.tasks.records[key]
        resources.tasks.records[key] = current.model_copy(
            update={"storage_revision": current.storage_revision + 1}
        )
        return result

    monkeypatch.setattr(runner, "inspect_drupal_rest_removals", changed_during_check)
    assert request(make_app(service), "POST", path, body).status_code == 409


def test_product_review_report_to_closure_api_sequence_and_exact_retry() -> None:
    service, resources, _ = make_service()
    stored, record, content = _review_report_case(resources)
    assert stored.current_run is not None
    app = make_app(service)
    task_path = f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
    report_path = _review_report_path(stored.task.task_id, record)
    review_path = f"{task_path}/review"

    with TestClient(
        app,
        base_url=f"http://127.0.0.1:{PORT}",
        headers={"X-Agent-Harness": "1"},
    ) as client:
        report_response = client.get(report_path)
        assert report_response.status_code == 200
        report_body = report_response.json()
        assert report_body["target"] == {
            "run_id": record.scope.run_id,
            "artifact_id": record.artifact_id,
            "sha256": record.content_sha256,
            "byte_count": len(content),
            "media_type": "application/json",
        }
        assert report_body["report"]["project_id"] == PROJECT_ID
        assert report_body["report"]["task_id"] == stored.task.task_id
        assert report_body["report"]["final_message"] == "Published change summary"
        review_body = {
            "decision": "APPROVED",
            "result_artifact_id": report_body["target"]["artifact_id"],
            "result_artifact_sha256": report_body["target"]["sha256"],
        }

        accepted = client.post(review_path, json=review_body)
        assert accepted.status_code == 200
        accepted_body = accepted.json()
        assert accepted_body["review"]["decision"] == "APPROVED"
        assert accepted_body["review"]["task_state"] == "COMPLETED"
        assert accepted_body["review"]["result_artifact_id"] == record.artifact_id
        assert accepted_body["review"]["result_artifact_sha256"] == record.content_sha256

        closed_detail_response = client.get(task_path)
        assert closed_detail_response.status_code == 200
        closed_detail = closed_detail_response.json()
        assert closed_detail["task"]["state"] == "COMPLETED"
        assert closed_detail["current_run"]["run_id"] == stored.current_run.run_id
        assert closed_detail["current_run"]["state"] == "COMPLETED"
        assert closed_detail["review_target"] is None
        assert closed_detail["evidence"]["current_run_storage_revision"] is not None

        closed = resources.tasks.records[(PROJECT_ID, stored.task.task_id)]
        closed_bundle = resources.execution.get_run_bundle(stored.current_run)
        assert closed.review is not None
        assert closed.review.decision == "APPROVED"
        assert closed.review.result_artifact == ArtifactReference(
            artifact_id=record.artifact_id, scope=record.scope
        )
        assert closed.review.result_artifact_sha256 == record.content_sha256
        assert closed.closure is not None
        assert closed.closure.run_state == "COMPLETED"
        assert closed_bundle is not None
        assert closed.closure.run_storage_revision == closed_bundle.storage_revision
        assert closed_bundle.bundle.run.state == "COMPLETED"
        assert closed_bundle.bundle.task.state == "COMPLETED"
        assert closed_bundle.bundle.task.snapshot_id == stored.task.snapshot_id

        exact_retry = client.post(review_path, json=review_body)
        assert exact_retry.status_code == 200
        assert exact_retry.json() == accepted_body
        assert resources.tasks.records[(PROJECT_ID, stored.task.task_id)] == closed
        assert resources.execution.get_run_bundle(stored.current_run) == closed_bundle

        altered = {**review_body, "result_artifact_id": "artifact.changed"}
        refused = client.post(review_path, json=altered)
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "review_conflict"
        retained = resources.tasks.records[(PROJECT_ID, stored.task.task_id)]
        assert retained.review is not None
        assert retained.review.decision == "APPROVED"
        assert retained.review.result_artifact.artifact_id == record.artifact_id
        assert retained.review.result_artifact_sha256 == record.content_sha256
        assert retained == closed
        assert resources.execution.get_run_bundle(stored.current_run) == closed_bundle


@pytest.mark.parametrize(
    "query",
    [
        "",
        "run_id=run.product-api.detail&artifact_id=artifact.product-api.report",
        "run_id=run.product-api.detail&artifact_id=artifact.product-api.report&sha256="
        + "a" * 64
        + "&extra=unexpected",
        "run_id=run.product-api.detail&run_id=run.product-api.detail&"
        "artifact_id=artifact.product-api.report&sha256=" + "a" * 64,
        "run_id=run.product-api.detail&artifact_id=artifact.product-api.report&sha256=" + "A" * 64,
        "x=" + "a" * 1024,
    ],
)
def test_product_review_report_rejects_malformed_selectors_without_reading_bytes(
    query: str,
) -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record, query=query),
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "invalid_request"
    assert resources.artifacts.read_calls == []


def test_product_review_report_rejects_mismatched_target_before_content_read() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)
    query = f"run_id={record.scope.run_id}&artifact_id={record.artifact_id}&sha256={'c' * 64}"

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record, query=query),
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_target_changed"
    assert resources.artifacts.read_calls == []


def test_product_review_report_without_current_target_does_not_read_content() -> None:
    service, resources, _ = make_service()
    stored = _detail_task(task_id="task.product-api.no-report-target")
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    assert stored.current_run is not None
    resources.execution.runs[stored.current_run] = _detail_run(stored)

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        "/review-report?run_id=run.product-api.detail&artifact_id=artifact.product-api.report&sha256="
        + "a"
        * 64,
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert resources.artifacts.read_calls == []


@pytest.mark.parametrize(
    "content",
    [
        b'{"report_kind":"PRODUCT_CHANGE_REPORT","report_kind":"PRODUCT_CHANGE_REPORT"}',
        b'{ "report_kind": "PRODUCT_CHANGE_REPORT" }',
        b"not json",
    ],
)
def test_product_review_report_rejects_noncanonical_or_invalid_bytes_safely(
    content: bytes,
) -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources, content=content)
    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_report_unavailable"
    assert content.decode(errors="ignore") not in response.content.decode()


def test_product_review_report_missing_bytes_is_sanitized() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)
    resources.artifacts.contents.clear()

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_report_unavailable"
    assert "locator" not in response.content.decode()


def test_product_review_report_rejects_foreign_report_identity_safely() -> None:
    service, resources, _ = make_service()
    foreign = ProductChangeReport(
        project_id=PROJECT_ID,
        task_id="task.product-api.foreign",
        branch_name="feature/report",
        base_commit_id="a" * 40,
        head_commit_id="b" * 40,
        diff_stat="1 file changed",
        final_message="Foreign report",
    )
    stored, record, _ = _review_report_case(resources, content=encode_change_report(foreign))
    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "product_review_report_unavailable"
    assert "Foreign report" not in response.content.decode()


def test_product_review_report_refuses_oversized_metadata_before_content_read() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)
    oversized = record.model_copy(update={"byte_count": 1_048_577})
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=record.scope)
    resources.execution.artifacts[
        (PROJECT_ID, stored.task.task_id, record.scope.run_id, record.artifact_id)
    ] = oversized
    stored = _review_target_case(
        resources,
        stored.task.task_id,
        result_references=(reference,),
        artifact_records=(oversized,),
    )

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, oversized),
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert resources.artifacts.read_calls == []


def test_product_review_report_refuses_wrong_media_type_before_content_read() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)
    wrong_media = record.model_copy(update={"media_type": "text/plain"})
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=record.scope)
    stored = _review_target_case(
        resources,
        stored.task.task_id,
        result_references=(reference,),
        artifact_records=(wrong_media,),
    )

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, wrong_media),
    )

    assert response.status_code == 503
    assert resources.artifacts.read_calls == []


def test_product_review_report_rechecks_task_revision_after_decode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)
    original_read = resources.artifacts.read_artifact

    def read_then_advance(record_value: ArtifactRecord) -> bytes | None:
        content = original_read(record_value)
        current = resources.tasks.records[(PROJECT_ID, stored.task.task_id)]
        resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = current.model_copy(
            update={"storage_revision": current.storage_revision + 1}
        )
        return content

    monkeypatch.setattr(resources.artifacts, "read_artifact", read_then_advance)
    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_target_changed"


def test_product_review_report_binds_content_digest_across_history_aba(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, resources, _ = make_service()
    stored, record_a, content_a = _review_report_case(resources)
    report_b = ProductChangeReport(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        branch_name="feature/reporx",
        base_commit_id="a" * 40,
        head_commit_id="c" * 40,
        diff_stat="2 file changed",
        final_message="Published change summarv",
    )
    content_b = encode_change_report(report_b)
    assert len(content_b) == len(content_a)
    record_b = _detail_artifact(
        stored,
        record_a.artifact_id,
        run_id=record_a.scope.run_id,
        digest=hashlib.sha256(content_b).hexdigest(),
        byte_count=len(content_b),
        media_type="application/json",
    )
    key = (PROJECT_ID, stored.task.task_id, record_a.scope.run_id, record_a.artifact_id)
    original_history_read = resources.execution.get_artifact
    original_content_read = resources.artifacts.read_artifact
    history_reads = 0

    def history_with_transient_b(reference: ArtifactReference) -> ArtifactRecord | None:
        nonlocal history_reads
        history_reads += 1
        if history_reads == 3:
            resources.execution.artifacts[key] = record_b
            resources.artifacts.contents[key] = content_b
            return record_b
        return original_history_read(reference)

    def content_read_then_restore_a(record_value: ArtifactRecord) -> bytes | None:
        content = original_content_read(record_value)
        resources.execution.artifacts[key] = record_a
        resources.artifacts.contents[key] = content_a
        return content

    monkeypatch.setattr(resources.execution, "get_artifact", history_with_transient_b)
    monkeypatch.setattr(resources.artifacts, "read_artifact", content_read_then_restore_a)
    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record_a),
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_report_unavailable"
    assert history_reads == 3
    assert resources.execution.artifacts[key] == record_a
    assert resources.artifacts.contents[key] == content_a
    assert len(resources.artifacts.read_calls) == 1


def test_product_review_report_rejects_changed_candidate_after_decode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, resources, _ = make_service()
    stored, record, _ = _review_report_case(resources)
    new_report = ProductChangeReport(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        branch_name="feature/newer",
        base_commit_id="a" * 40,
        head_commit_id="c" * 40,
        diff_stat="2 files changed",
        final_message="New candidate",
    )
    new_content = encode_change_report(new_report)
    new_digest = hashlib.sha256(new_content).hexdigest()
    new_record = _detail_artifact(
        stored,
        "artifact.product-api.new-report",
        run_id=record.scope.run_id,
        digest=new_digest,
        byte_count=len(new_content),
        media_type="application/json",
    )
    new_reference = ArtifactReference(artifact_id=new_record.artifact_id, scope=new_record.scope)
    original_read = resources.artifacts.read_artifact

    def read_then_replace_target(record_value: ArtifactRecord) -> bytes | None:
        content = original_read(record_value)
        current = resources.tasks.records[(PROJECT_ID, stored.task.task_id)]
        resources.execution.artifacts[
            (PROJECT_ID, stored.task.task_id, new_record.scope.run_id, new_record.artifact_id)
        ] = new_record
        resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = current.model_copy(
            update={
                "task": current.task.model_copy(update={"result_artifact_refs": (new_reference,)})
            }
        )
        return content

    monkeypatch.setattr(resources.artifacts, "read_artifact", read_then_replace_target)
    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_target_changed"


def test_product_review_report_refuses_final_resource_validation_failure() -> None:
    service, resources, _ = make_service()
    stored, record, content = _review_report_case(resources)
    resources.validate_errors[3] = RuntimeError("private resource path")

    response = request(
        make_app(service),
        "GET",
        _review_report_path(stored.task.task_id, record),
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_review_report_unavailable"
    assert content.decode() not in response.content.decode()
    assert "private resource path" not in response.content.decode()
    assert len(resources.artifacts.read_calls) == 1


def test_product_review_report_route_documents_exact_selectors() -> None:
    service, _, _ = make_service()
    operation = make_app(service).openapi()["paths"][
        "/api/v1/product/projects/{project_id}/tasks/{task_id}/review-report"
    ]["get"]

    assert operation["summary"] == "Read the exact current Product review report"
    assert {parameter["name"] for parameter in operation["parameters"]} == {
        "project_id",
        "task_id",
        "run_id",
        "artifact_id",
        "sha256",
    }


def _task_with_artifact(
    content: bytes,
    *,
    category: str = "result",
    artifact_id: str = "artifact.product-api.download",
    run_id: str = "run.product-api.prior",
    media_type: str | None = "text/plain",
) -> tuple[StoredTaskRecord, ArtifactRecord, bytes]:
    stored = _detail_task()
    scope = RunScope(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        run_id=run_id,
    )
    digest = hashlib.sha256(content).hexdigest()
    record = ArtifactRecord(
        artifact_id=artifact_id,
        scope=scope,
        locator=artifact_locator(digest),
        content_sha256=digest,
        byte_count=len(content),
        media_type=media_type,
        created_at=NOW,
    )
    reference = ArtifactReference(artifact_id=artifact_id, scope=scope)
    task = (
        stored.task.model_copy(update={"result_artifact_refs": (reference,)})
        if category == "result"
        else stored.task.model_copy(update={"validation_artifact_refs": (reference,)})
    )
    return stored.model_copy(update={"task": task}), record, content


def _register_artifact(
    resources: FakeResources,
    stored: StoredTaskRecord,
    record: ArtifactRecord,
    content: bytes | None,
) -> None:
    reference_key = (
        record.scope.project_id,
        record.scope.task_id,
        record.scope.run_id,
        record.artifact_id,
    )
    resources.tasks.records[(stored.task.project_id, stored.task.task_id)] = stored
    resources.execution.artifacts[reference_key] = record
    if content is not None:
        resources.artifacts.contents[reference_key] = content


@pytest.mark.parametrize("category", ["result", "validation"])
def test_product_task_artifact_returns_exact_verified_declared_bytes_and_headers(
    category: str,
) -> None:
    service, resources, _ = make_service()
    expected = b"verified product artifact bytes\n"
    stored, record, content = _task_with_artifact(expected, category=category)
    _register_artifact(resources, stored, record, content)
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
        extra_headers={b"range": b"bytes=0-3"},
    )

    assert response.status_code == 200
    assert response.content == expected
    assert response.headers["content-type"] == "text/plain"
    assert response.headers["content-length"] == str(len(expected))
    assert response.headers["x-content-sha256"] == record.content_sha256
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="{record.artifact_id}"'
    )
    assert "content-range" not in response.headers
    assert resources.tasks.get_calls == [(PROJECT_ID, stored.task.task_id)]
    assert len(resources.execution.artifact_calls) == 3
    assert len(resources.artifacts.read_calls) == 1


def test_product_task_artifact_uses_octet_stream_when_media_type_is_absent() -> None:
    service, resources, _ = make_service()
    stored, record, content = _task_with_artifact(b"binary", media_type=None)
    _register_artifact(resources, stored, record, content)
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "application/octet-stream"


def test_product_task_artifact_undeclared_id_returns_404_without_route_artifact_lookup() -> None:
    service, resources, _ = make_service()
    stored, record, content = _task_with_artifact(b"declared")
    _register_artifact(resources, stored, record, content)
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        "/artifacts/artifact.product-api.undeclared",
    )

    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "not_found"
    assert len(resources.tasks.get_calls) == 1
    assert resources.execution.artifact_calls == []
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_refuses_129_references_before_artifact_history_lookup() -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    references = tuple(
        ArtifactReference(
            artifact_id=f"artifact.product-api.bound-{index}",
            scope=RunScope(
                project_id=PROJECT_ID,
                task_id=stored.task.task_id,
                run_id="run.product-api.prior",
            ),
        )
        for index in range(129)
    )
    stored = stored.model_copy(
        update={"task": stored.task.model_copy(update={"result_artifact_refs": references})}
    )
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        "/artifacts/artifact.product-api.bound-0",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_artifact_unavailable"
    assert resources.execution.artifact_calls == []
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_refuses_ambiguous_id_before_route_artifact_lookup() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _task_with_artifact(b"first")
    second_scope = RunScope(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        run_id="run.product-api.other",
    )
    second_reference = ArtifactReference(artifact_id=record.artifact_id, scope=second_scope)
    stored = stored.model_copy(
        update={
            "task": stored.task.model_copy(update={"validation_artifact_refs": (second_reference,)})
        }
    )
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "artifact_ambiguous"
    assert resources.execution.artifact_calls == []
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_deduplicates_identical_references() -> None:
    service, resources, _ = make_service()
    stored, record, content = _task_with_artifact(b"same reference")
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=record.scope)
    stored = stored.model_copy(
        update={
            "task": stored.task.model_copy(
                update={
                    "result_artifact_refs": (reference, reference),
                    "validation_artifact_refs": (reference,),
                }
            )
        }
    )
    _register_artifact(resources, stored, record, content)
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 200
    assert response.content == content
    assert len(resources.artifacts.read_calls) == 1


def test_product_task_artifact_hides_absent_foreign_and_fixture_tasks() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    absent = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.absent/artifacts/artifact.absent",
    )
    foreign_project = request(
        app,
        "GET",
        "/api/v1/product/projects/project.foreign/tasks/task.hidden/artifacts/artifact.hidden",
    )
    assert foreign_project.status_code == 404
    assert resources.tasks.get_calls == [(PROJECT_ID, "task.absent")]
    foreign = _detail_task(task_id="task.foreign")
    resources.tasks.records[(PROJECT_ID, foreign.task.task_id)] = foreign.model_copy(
        update={"task": foreign.task.model_copy(update={"project_id": "project.foreign"})}
    )
    foreign_task = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.foreign/artifacts/artifact.hidden",
    )
    fixture = _detail_task(task_id="task.fixture")
    resources.tasks.records[(PROJECT_ID, fixture.task.task_id)] = fixture.model_copy(
        update={"task": fixture.task.model_copy(update={"runner_kind": "FIXTURE"})}
    )
    fixture_task = request(
        app,
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.fixture/artifacts/artifact.hidden",
    )

    for response in (absent, foreign_project, foreign_task, fixture_task):
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == absent.json()
    assert resources.execution.artifact_calls == []
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_validates_ids_before_task_access() -> None:
    service, resources, _ = make_service()
    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.valid/artifacts/bad%20id",
    )

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert resources.tasks.get_calls == []
    assert resources.execution.artifact_calls == []
    assert resources.artifacts.read_calls == []


@pytest.mark.parametrize("failure", ["missing", "digest", "length", "content_error"])
def test_product_task_artifact_fails_closed_without_returning_unverified_bytes(
    failure: str,
) -> None:
    service, resources, _ = make_service()
    stored, record, content = _task_with_artifact(b"expected bytes")
    stored_bytes: bytes | None = content
    if failure == "missing":
        stored_bytes = None
    elif failure == "digest":
        stored_bytes = b"Expected bytes"
    elif failure == "length":
        stored_bytes = b"short"
    if failure == "digest":
        assert stored_bytes is not None
        assert stored_bytes != content
        assert len(stored_bytes) == record.byte_count
    _register_artifact(resources, stored, record, stored_bytes)
    if failure == "content_error":
        resources.artifacts.error = RuntimeError("/private/content-store.sqlite")

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_artifact_unavailable"
    assert b"expected bytes" not in response.content
    assert b"/private/" not in response.content


def test_product_task_artifact_rejects_mismatched_history_before_content_read() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _task_with_artifact(b"expected bytes")
    wrong_scope = RunScope(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        run_id="run.product-api.wrong",
    )
    resources.tasks.records[(PROJECT_ID, stored.task.task_id)] = stored
    resources.execution.artifacts[
        (PROJECT_ID, stored.task.task_id, record.scope.run_id, record.artifact_id)
    ] = record.model_copy(update={"scope": wrong_scope})

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_artifact_unavailable"
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_rejects_crlf_media_type_before_content_read() -> None:
    service, resources, _ = make_service()
    stored, record, _ = _task_with_artifact(b"content", media_type="text/plain\r\nX-Injected: yes")
    _register_artifact(resources, stored, record, b"content")

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_artifact_unavailable"
    assert "x-injected" not in response.headers
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_refuses_content_over_storage_ceiling() -> None:
    service, resources, _ = make_service()
    stored = _detail_task()
    scope = RunScope(
        project_id=PROJECT_ID,
        task_id=stored.task.task_id,
        run_id="run.product-api.prior",
    )
    record = ArtifactRecord(
        artifact_id="artifact.product-api.too-large",
        scope=scope,
        locator=artifact_locator("c" * 64),
        content_sha256="c" * 64,
        byte_count=16_777_217,
        media_type="application/octet-stream",
        created_at=NOW,
    )
    reference = ArtifactReference(artifact_id=record.artifact_id, scope=scope)
    stored = stored.model_copy(
        update={"task": stored.task.model_copy(update={"result_artifact_refs": (reference,)})}
    )
    _register_artifact(resources, stored, record, None)

    response = request(
        make_app(service),
        "GET",
        f"/api/v1/product/projects/{PROJECT_ID}/tasks/{stored.task.task_id}"
        f"/artifacts/{record.artifact_id}",
    )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "product_artifact_unavailable"
    assert resources.artifacts.read_calls == []


def test_product_task_artifact_openapi_documents_verified_download_route() -> None:
    service, _, _ = make_service()
    paths = make_app(service).openapi()["paths"]
    operation = paths[
        "/api/v1/product/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}"
    ]["get"]

    assert operation["summary"] == "Read a verified Product Task artifact"
    assert {item["name"] for item in operation["parameters"]} == {
        "project_id",
        "task_id",
        "artifact_id",
    }


def test_exact_retry_returns_same_identity_before_current_project_revision_check() -> None:
    service, resources, selector = make_service()
    app = make_app(service)
    first = submit(app)
    resources.configuration.latest_project = project(revision=2)
    replay = submit(app)

    assert first.status_code == 202
    assert replay.status_code == 202
    assert replay.json()["task"]["task_id"] == first.json()["task"]["task_id"]
    assert resources.submissions.register_calls == 1
    assert selector.calls == [(PROJECT_ID, 1)]


def test_submission_title_is_normalized_and_title_only_retry_conflicts() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    first = submit(app, display_title="  Review the patch  ")
    retry = submit(app, display_title="Review the patch")
    conflict = submit(app, display_title="Review a different patch")

    assert first.status_code == retry.status_code == 202
    assert conflict.status_code == 409
    assert resources.submissions.register_calls == 1
    retained = resources.submissions.records[(PROJECT_ID, "request.product-api.one")]
    assert retained.request.display_title == "Review the patch"


def test_same_request_id_with_changed_content_conflicts() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    assert submit(app).status_code == 202
    conflict = submit(app, goal="A different request")

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "submission_conflict"
    assert resources.submissions.register_calls == 1


def test_stale_revision_and_unbound_project_are_rejected_without_queue_write() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    stale = submit(app, expected_project_revision=2)
    foreign = request(
        app,
        "POST",
        "/api/v1/product/projects/project.foreign/tasks",
        {
            "expected_project_revision": 1,
            "goal": "Do not leak Product Projects",
            "acceptance_criteria": ["No record is written."],
            "client_request_id": "request.foreign",
        },
    )

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "revision_conflict"
    assert foreign.status_code == 404
    assert resources.submissions.register_calls == 0


def test_request_body_rejects_caller_selected_execution_pins() -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    response = submit(app, snapshot_id=SNAPSHOT_ID, role_id=ROLE_ID)

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert resources.submissions.register_calls == 0


def test_mismatched_snapshot_revision_is_refused_before_durable_queue_write() -> None:
    revision_two = project(revision=2)
    stale_snapshot = snapshot(project())
    service, resources, _ = make_service(revision_two, stale_snapshot)
    app = make_app(service)
    response = submit(app, expected_project_revision=2)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "product_configuration_unavailable"
    assert resources.submissions.register_calls == 0


@pytest.mark.parametrize("goal", ["", "   ", "line\x01feed"])
def test_blank_or_control_text_is_rejected(goal: str) -> None:
    service, resources, _ = make_service()
    app = make_app(service)
    response = submit(app, goal=goal)

    assert response.status_code == 422
    assert resources.submissions.register_calls == 0


def test_attempt_reconciliation_api_validates_exact_scope_and_sanitizes_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _, _ = make_service()
    calls: list[tuple[str, str, str, str, str]] = []
    detail: dict[str, Any] = {
        "task": {"state": "RECOVERING"},
        "current_run": {"run_id": "run.one"},
        "current_run_progress": {
            "steps": [{"attempts": [{"attempt_id": "attempt.one", "outcome": "UNKNOWN"}]}]
        },
    }

    def get_task(project_id: str, task_id: str) -> dict[str, Any]:
        if (project_id, task_id) != (PROJECT_ID, "task.one"):
            raise product_api.ProductTaskApiError(404, "not_found", "Task not found")
        return detail

    def reconcile(project_id: str, task_id: str, run_id: str, attempt_id: str, reason: str) -> Any:
        calls.append((project_id, task_id, run_id, attempt_id, reason))
        return SimpleNamespace(
            scope=SimpleNamespace(project_id=project_id, task_id=task_id, run_id="run.one"),
            attempt_id=attempt_id,
            status="RECONCILED",
            attempt_outcome="FAILED",
        )

    monkeypatch.setattr(service, "get_task", get_task)
    monkeypatch.setattr(service, "_attempt_reconciler", reconcile)
    app = make_app(service)
    base = f"/api/v1/product/projects/{PROJECT_ID}/tasks/task.one/attempts/"
    for suffix, body, status in [
        ("attempt.one/reconcile", {"run_id": "run.one", "reason": "  "}, 422),
        (
            "attempt.one/reconcile",
            {"run_id": "run.one", "reason": "ok", "task_id": "task.two"},
            422,
        ),
        ("attempt.other/reconcile", {"run_id": "run.one", "reason": "ok"}, 409),
        ("attempt.one/reconcile", {"run_id": "run.other", "reason": "ok"}, 409),
        ("attempt.one/reconcile", {"reason": "ok"}, 422),
    ]:
        response = request(app, "POST", base + suffix, body)
        assert response.status_code == status
        assert response.headers["cache-control"] == "no-store"
    assert not calls
    detail["task"]["state"] = "RUNNING"
    assert (
        request(
            app,
            "POST",
            base + "attempt.one/reconcile",
            {"run_id": "run.one", "reason": "ok"},
        ).status_code
        == 409
    )
    detail["task"]["state"] = "RECOVERING"
    detail["current_run_progress"]["steps"][0]["attempts"][0]["outcome"] = "FAILED"
    assert (
        request(
            app,
            "POST",
            base + "attempt.one/reconcile",
            {"run_id": "run.one", "reason": "ok"},
        ).status_code
        == 409
    )
    detail["current_run_progress"]["steps"][0]["attempts"][0]["outcome"] = "UNKNOWN"
    response = request(
        app,
        "POST",
        base + "attempt.one/reconcile",
        {"run_id": "run.one", "reason": "Reviewed"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "attempt_id": "attempt.one",
        "outcome": "FAILED",
        "effects": "UNKNOWN",
    }
    assert calls == [(PROJECT_ID, "task.one", "run.one", "attempt.one", "Reviewed")]

    def refused(*_args: str) -> Any:
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(service, "_attempt_reconciler", refused)
    response = request(
        app,
        "POST",
        base + "attempt.one/reconcile",
        {"run_id": "run.one", "reason": "Reviewed"},
    )
    assert response.status_code == 409
    assert b"secret internal detail" not in response.content
    assert response.headers["cache-control"] == "no-store"
