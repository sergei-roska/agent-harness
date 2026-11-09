from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from fastapi import FastAPI

from agent_harness.contracts import (
    AccountProfile,
    AgentDefinition,
    ConfigurationSnapshot,
    GlobalInstructionBundle,
    ProjectDefinition,
    RoleDefinition,
)
from agent_harness.contracts.product_submission import ProductTaskSubmissionRequest
from agent_harness.control_plane import product_api
from agent_harness.control_plane.app import create_app
from agent_harness.control_plane.product_api import ProductTaskSubmissionService
from agent_harness.core.product_snapshot import PRODUCT_WORKSPACE_REF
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

PORT = 8766
PROJECT_ID = "project.product-api"
ROLE_ID = "role.developer"
AGENT_ID = "agent.developer"
SNAPSHOT_ID = "snapshot.product-api"
NOW = datetime(2026, 11, 9, 12, tzinfo=UTC)


def project(revision: int = 1) -> ProjectDefinition:
    return ProjectDefinition(
        project_id=PROJECT_ID,
        config_revision=revision,
        name="Product API project",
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

    def get_latest_project(self, project_id: str) -> ProjectDefinition | None:
        return self.latest_project if project_id == PROJECT_ID else None

    def get_project_revision(self, project_id: str, revision: int) -> ProjectDefinition | None:
        self.project_reads.append((project_id, revision))
        if project_id == PROJECT_ID and revision == self.latest_project.config_revision:
            return self.latest_project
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


class FakeResources:
    def __init__(
        self, selected_project: ProjectDefinition, selected_snapshot: ConfigurationSnapshot
    ):
        self.configuration = FakeConfiguration(selected_project, selected_snapshot)
        self.catalog = FakeCatalog(selected_snapshot)
        self.submissions = FakeSubmissions()
        self.bindings = (FakeBinding(project_id=PROJECT_ID, role_id=ROLE_ID),)
        self.validate_calls = 0

    def validate(self) -> None:
        self.validate_calls += 1


@dataclass(frozen=True)
class FakeBinding:
    project_id: str
    role_id: str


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
) -> tuple[ProductTaskSubmissionService, FakeResources, FixedSnapshotSelector]:
    selected_project = selected_project or project()
    selected_snapshot = selected_snapshot or snapshot(selected_project)
    resources = FakeResources(selected_project, selected_snapshot)
    selected_selector = selector or FixedSnapshotSelector()
    return (
        ProductTaskSubmissionService(cast(Any, resources), snapshot_selector=selected_selector),
        resources,
        selected_selector,
    )


def request(
    app: FastAPI,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> LocalResponse:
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
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", f"127.0.0.1:{PORT}".encode("ascii")),
            (b"content-type", b"application/json"),
            (b"x-agent-harness", b"1"),
        ],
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
