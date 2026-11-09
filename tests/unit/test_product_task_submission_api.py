from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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
    RunScope,
    TaskRecord,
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
from agent_harness.state.tasks import StoredTaskRecord, TaskPage, TaskPageCursor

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


class FakeTasks:
    def __init__(self) -> None:
        self.pages: dict[str | None, TaskPage] = {}
        self.calls: list[tuple[str, TaskPageCursor | None, int]] = []
        self.error: Exception | None = None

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


class FakeResources:
    def __init__(
        self, selected_project: ProjectDefinition, selected_snapshot: ConfigurationSnapshot
    ):
        self.configuration = FakeConfiguration(selected_project, selected_snapshot)
        self.catalog = FakeCatalog(selected_snapshot)
        self.submissions = FakeSubmissions()
        self.tasks = FakeTasks()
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


def _stored_task(
    task_id: str,
    created_at: datetime,
    *,
    storage_revision: int = 1,
    current_run_id: str | None = None,
) -> StoredTaskRecord:
    task = TaskRecord(
        project_id=PROJECT_ID,
        task_id=task_id,
        snapshot_id=SNAPSHOT_ID,
        goal="The private Task goal is not part of a list summary.",
        acceptance_criteria=("The Task journal is retained.",),
        runner_kind="PRODUCT",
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


def test_product_task_list_returns_bounded_project_pages_and_scoped_cursor() -> None:
    service, resources, _ = make_service()
    first_task = _stored_task(
        "task.product-api.first",
        NOW,
        storage_revision=3,
        current_run_id="run.product-api.first",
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
